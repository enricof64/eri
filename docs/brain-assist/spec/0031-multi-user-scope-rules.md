## 31. Multi-user scope rules (2026-10-11, multi-user audit PR 7)

The admin stays admin; every other person is a normal member: their
own data plus the shared groups (`family`) they are a MEMBER of in the registry.

| Rule | Where | What |
|---|---|---|
| Readable vs writable (finding 11) | `auth.Principal.writable`, `ensure_write()` | Reads: every scope of the token (self, member groups, `reader` grants such as bob → assistant). Writes (add/patch/delete memory, journal, journal audio, contact note, new contact, `remember`, `journal_note`): self + shared groups the user is a member of (`registry.memberships`). A reader grant is read-only → 403 `scope.read_only`. `all` tokens unchanged. Vikunja tasks (and the wiki "household" notebooks): only the install's primary user, not whoever can read it. |
| Location (finding 12) | §10-bis | Off by default; separate consent for history; audience membership; app routes guarded. |
| Shared conversations (finding 14) | `orchestrator.start_turn`, `auth.shared_principal`, `memory_end` | A conversation owned by a shared account runs with the shared scope only (`family`): reads, writes, prompt persona, MCP servers, owner-only tools. The speaker is kept for the prompt («Scrive Alice»), model choice and paid-model billing. Shared conversations (app or WhatsApp couple group) never open an end-of-conversation memory episode (`skipped_shared`). |
| ERI Code clients (finding 18) | §25.10 | `CODE_TOKEN_NAMES`. |
| Push (finding 24) | `push.register` | An endpoint registered by another user → 409 `push.endpoint_taken` (a stale one, token revoked, can be replaced). |
| Partner home perimeter (finding 25) — **since §31.3 only on the global token** | `tools/home.py`, `tools/camera.py` | Owners = `HOME_OWNERS` (default `MAIL_OWNERS`) or `all`. Everyone else (partner in app/DM, the couple group, a shared conversation judged by its speaker): phone / device-tracker sensors never visible (`PERSONAL` + `HOME_PERSONAL_PATTERN`); `home_control` only on `HOME_PARTNER_DOMAINS` (default `light,climate,media_player`) in shared rooms — `HOME_PARTNER_AREAS` if set, else every HA area except `HOME_PRIVATE_AREAS` (default `studio,ufficio,office,server`), entities without an area refused — plus `HOME_PARTNER_ENTITIES`; `camera_look` only for owners and the shared group's own principal (couple WhatsApp group, as decided on 07/10). |
| `/v1/app/system` (finding 26) | `app_routes_brain.app_system` | Ingest sources' `last_error` only for admins (`is_admin` or `all`). |
| Stored principals (finding 26) | `auth.current_scope` | Background tasks and schedules re-check their stored scope against the registry at run time: only self + groups still a member of; a removed/inactive user → `scope.user_gone`. |

### 31.1 Access control lives in each service (2026-10-11, branch `sec/connectors-home-media`)

Product decision (the owner, admin): ERI does not re-implement what a person may do in an
external service. Each person links **their own** account of the service in the «moduli
collegati» (dashboard *Impostazioni → I miei collegamenti*; per-user connectors, mem0-api `brain_user_services`), and every call Second
Brain makes for them uses **those** credentials, so they get exactly what their account allows
there. The global/environment credentials are a fallback **only for the primary user** (the rule
every per-user connector already follows in `GET /v1/internal/connections`). A person without the
connector is told «collega il tuo account X nei moduli collegati» — never silently served with
Alice's. For services with one shared key (Radarr, Sonarr, Deluge, SABnzbd, Prowlarr, slskd,
Aurral, Jellyseerr) each person may still hold their own entry with the key the admin chooses to
give them; without it those tools are unavailable to them.

**Who is acting** (`assist/caller.py`, `acting_user`): the profile's user in a private chat; in a
SHARED conversation (§31, finding 14) the person writing (`principal.speaker`), never the group;
in the couple's WhatsApp group the sender (`channel.sender_user`, from the verified WhatsApp
identity) when they are a person of the registry, else the group itself (a shared account may
have its own connector, set by the admin). Approvals of OpenAPI write tools freeze the acting
person in the payload (`acting_user`) and run with their credentials.

### 31.2 Connectors (catalogue `packages/brain_core/connectors/`)

New per-user, credential-only connectors (nothing is ingested; `consumers` say who reads them).
No `env` mapping: their legacy keys live in the service that uses them (brain-assist,
media-agent), which applies them to the primary user only.

| Key | Fields (secrets masked) | Used by |
|---|---|---|
| `home_assistant` | `url` (empty = server's `HA_URL`), `token` (long-lived) | brain-assist home tools (§31.3) |
| `jellyfin` | `url`, `api_key` **or** `username` + `password` | media-agent (§31.4) |
| `radarr`, `sonarr`, `prowlarr`, `sabnzbd`, `aurral`, `slskd`, `jellyseerr`, `audiobookshelf` | `url`, `api_key` | media-agent |
| `deluge` | `url`, `password` (web UI) | media-agent |
| `navidrome` | `url`, `username`, `password` | media-agent |

They appear by themselves in the dashboard (form generated from `GET /v1/connectors`; categories
`casa`, `media`). **«Prova»** button: a connector may declare `probe(cfg)` — ONE authenticated
status request — and `testable = True`; `POST /v1/users/<u>/services/<key>/test` (self or admin)
sends it with the SAVED config and answers only `{ok, status, reason}` (`ok`, `rejected`,
`unreachable`, `incomplete`, `failed`), never the body, never following redirects. An empty URL
cannot be tested from mem0-api (only the consuming service knows the default instance): reason
`incomplete`, the first real use reports problems. Aurral has no documented status call: no
button. The Android apps have no connector screen (they point to the dashboard): nothing to change
there.

### 31.3 Home Assistant with the caller's own account

`home_state`, `home_control`, `camera_look` (`tools/home.py`, `tools/camera.py`):
1. credentials = the acting person's `home_assistant` connector (registry, 60 s cache via
   `userconn.connections`); URL empty → `HA_URL`; a different URL must be `HA_URL` or listed in
   `HA_ALLOWED_URLS` (no proxy to hosts chosen by a user);
2. else, **only for the primary user**, `HA_URL`/`HA_TOKEN` — also when mem0-api is down, so
   Alice's behaviour does not depend on it and is unchanged;
3. else «Home Assistant non è collegato per questo profilo: collega il tuo account Home Assistant
   in Impostazioni → Moduli collegati …», Home Assistant is not called (registry down → «riprova»).

With a person's own token there is **no Second-Brain-side perimeter**: HA enforces (a restricted HA
user simply does not see/cannot call what is not theirs; a 401/403 is reported as such). The
old PR 119 partner perimeter (phone/device-tracker sensors hidden, `home_control` only on
`HOME_PARTNER_DOMAINS` in shared rooms, `camera_look` only for owners and the couple group's own
principal) applies only when a non-owner profile runs on the global token — with rule 2 that is
the couple's WhatsApp group when the primary user writes (unchanged from before). The safety
allowlist of `home_control` (light/switch/climate/media_player services) and the DENY list
(alarm, locks, sirens, privacy switches…) apply to everybody. `camera_look` is now offered to
every profile (secretary excluded); visibility of cameras is HA's. HA states/areas caches are per
account (URL + token hash), never shared between people.

### 31.4 ERI media (media-agent) acts as the caller

Same mechanism as ERI Chef (§30.6), extended to a server over several services.
- **brain-assist** `MCP_USER_CONNECTORS` accepts bundles: `radarr+sonarr+jellyfin+…=http://media-agent:8000`.
  Every call to that server carries `X-Brain-User: <acting person>` and `X-Brain-Connectors:
  base64url(JSON {connector: {field: value}})` with the acting person's own configuration of each
  connector of the bundle they have (nothing about anybody else). A bundle never fails in
  brain-assist for a missing connector — which tool needs which service, and the primary user's
  legacy keys, are the server's knowledge. Registry down → `mcp.user_connector_unavailable`,
  nothing called. `X-Brain-Connectors` is a reserved header like the others.
- **media-agent** (separate repo, `HANDOFF.md`): every request except `/health` and `/openapi.json`
  needs `Authorization: Bearer $MEDIA_API_KEY` (unset → 503 on everything) and `X-Brain-User`
  (401). Per request, `serve(svc)` returns the caller's connector credentials; the `.env` keys
  only for `MEDIA_PRIMARY_USER` (default: the instance owner); otherwise **403** «collega il tuo account X …»
  and the service is not called (soft checks such as `stato_download`/`salute` say «non
  collegato»). Personal URLs limited to the `.env` URL of that service or `MEDIA_ALLOWED_URLS`.
  Jellyfin: key/token, or username+password → `AuthenticateByName` as that user. Tools working on
  the server's files (`organizza_*`, malware checks, the Calibre catalogue/reading state of all
  users, `importa_libro`) have no per-person account: `MEDIA_FILE_USERS` only (default the primary
  user). Confirmation codes are bound to the person who asked. Compose: no published port
  (audit finding 23), only `librechat-network`.

**Deploy** (not done by the PR): (1) redeploy **mem0-api** first (new catalogue; until then
`/v1/internal/connections/<new key>` is 404 → brain-assist treats it as «registry unavailable»:
the primary user keeps working on env credentials, others get «riprova»); (2) brain-assist:
optionally `HA_ALLOWED_URLS`; `MCP_USER_CONNECTORS=mealie=http://chef-agent:8000,radarr+sonarr+jellyfin+sabnzbd+prowlarr+deluge+aurral+slskd+navidrome+jellyseerr+audiobookshelf=http://media-agent:8000`
(the URL exactly as the "Media Library" server is saved); redeploy; (3) media-agent: `.env`
`MEDIA_API_KEY=<long random>`, the same value as the server's auth header in ERI Chat (MCP server
"Media Library": `Authorization: Bearer …`), rebuild. Alice can keep the env fallback or store
their own entries (`PATCH /v1/users/alice/services/<key> {"config": {…}}`, or the dashboard).
Bob: `docs/guide/moduli-collegati.md`. Tests: `brain-assist/tests/test_home_connectors.py`,
`test_openapi_userconn.py`, `test_multiuser_scopes.py`; `mem0-api/tests/test_connector_probe.py`;
`packages/brain_core/connectors/test_registry.py`; media-agent `test_identity.py`.
