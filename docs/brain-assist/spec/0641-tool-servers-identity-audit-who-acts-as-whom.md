## 641. Tool servers: who acts as whom (2026-11-26, branch `docs/tool-server-identity-audit`)

### 641.1 Rule

Every tool server of the MCP registry is one of three things, decided on purpose and never by accident:

- **per person**: each person acts with their own account (own token or own identity), a person without it is told to link it and the server is not called; there is no shared token to fall back to;
- **general by choice**: the server holds nothing personal, everybody gets the same answers;
- **admin only**: it works on the administrator's own machine or access and is never shared (§447, `NEVER_SHARED_SLUGS`).

### 641.2 The servers

| Server (slug) | Kind | How the person is identified | Notes |
|---|---|---|---|
| chef | per person | connector `mealie`, `MCP_USER_CONNECTORS` (§30.6) | own Mealie household |
| finance | per person | connector `wealthfolio` through the signed broker (§32, `MCP_BROKER_TRUSTED`) | accounts scoped by the operator's scopes file |
| health | per person | connector for Open Wearables through the signed broker (§32) | |
| media | per person | bundle of connectors (Radarr, Sonarr, Jellyfin, SABnzbd…), §31.4 | the keys in the server's environment serve the primary user only |
| tarot | per person | signed broker identity → Tarot profile (`TAROT_USER_MAP`), §43.3 | no token per person: Tarot has profiles, not accounts; the template token only lets brain-assist in |
| trip | per person | connector `trip`, token sent as `X-API-Token` (§640) | one shared registry row, one token per person, no stored token |
| fisco | general by choice | none | public tax/legal corpus, nothing personal (the server is not in this repository) |
| server-ops | admin only | n/a | never shared |
| unraid | admin only | n/a | never shared |

### 641.3 Tarot: verified

`tarot-mcp` acts only on the profile of the caller: the signed identity (`X-Brain-Identity`, verified with `TAROT_BROKER_JWKS`)
is mapped to a profile by `TAROT_USER_MAP`; an identified person who is not in the map is refused; a request naming other
profiles (`user_ids`) is refused. The same registry row therefore serves every person, each on their own profile, and the
per-person connector scheme is NOT needed (there is no secret per person to broker). What brain-assist guarantees on its side:
the template is flagged `per_person` (§446), identity policy `MCP_BROKER_IDENTITY` defaults to `all` (every server gets the
signed identity), and the call to a server is built per caller. What it cannot guarantee from this repository: the Tarot side
(its own project). To be checked on the live installation by the operator: `TAROT_USER_MAP` lists every person, `TAROT_BROKER_JWKS`
is set (otherwise the server falls back to the registration token's scope: an `all` service token would not separate people),
and the audience matches the URL of the registered row.
