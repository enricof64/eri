[Index](README.md)

# Dedicated credentials for the MCP servers

The two MCP servers that you expose (the Brain MCP and the Coding MCP, `eri-mcp` / `eri-mcp-coding`) call the internal REST
APIs with `BRAIN_REST_TOKEN`, the one service credential every container of the stack shares. If an exposed MCP process is
compromised, that value is stolen with it. This page replaces it, **for the MCP servers only**, with one dedicated token
each that can reach only the routes that server's tools call. Background, the route-by-route analysis and the honest limits:
[`../dev/mcp-token-scoping.md`](../dev/mcp-token-scoping.md).

What a preset token is: scope `all` (one MCP process serves several people and clamps them itself), expires after 90 days,
no idle timeout, created on the host only. Everything not on its list answers `403` with `X-Error-Code: token.preset`:
administration, minting or revoking tokens, erase and export, grants, connector routes, other `/v1/internal/*` routes, the
settings, the ingest routes.

| Preset | For | Variable |
|---|---|---|
| `brain` | the Brain MCP (`MCP_ENDPOINTS=brain`, the split setup) | `BRAIN_REST_TOKEN_MCP_BRAIN` |
| `coding` | the Coding MCP (`MCP_ENDPOINTS=coding`, the split setup) | `BRAIN_REST_TOKEN_MCP_CODING` |
| `combined` | one MCP-only container holding both (`brain,coding`): `eri-core-mcp` of `docker-compose.core-mcp.yml` | `BRAIN_REST_TOKEN_MCP_COMBINED` |

Prefer the split (`docker-compose.mcp-split.yml`): each process then holds the smaller set. Where the MCP runs *inside* the core
container (`eri-core`, the default core topology) or as the plain `eri-mcp` of `docker-compose.yml`, nothing is wired: in the
core container the MCP shares the API's process, so a dedicated token would protect nothing; use the split overlay or
`docker-compose.core-mcp.yml` to expose the MCP separately. The MCP code reads the value from
`BRAIN_REST_TOKEN` in its own container, as before; the compose files map the dedicated variable onto it and fall back to the
stack token when it is unset.

## Requirements

An ERI version that contains the preset rule (the images of the release that ships this page), on **eri-brain-api and
eri-rag-api both**: an older eri-rag-api would not hold the token to its list. `REST_AUTH_MODE=enforce` (the default).

## 1. Mint

On the host, from the stack folder. The value is printed **once**, alone on its line on stdout; everything else goes to
stderr. Keep it out of your shell history and logs:

```sh
(umask 077; scripts/eri-admin mint-token --preset brain > /root/mcp-brain.token)
```

It prints, on the terminal, which slot was used (`mcp-brain-a`), the id and the expiry. `--days N` changes the lifetime
(1 to 365, default 90). `--slot a|b` names the slot (default: the first free one). `--out FILE` writes the value to a file
**inside the container**, mode 0600, instead of stdout (useful only with a mounted directory). A slot that exists is never
replaced. Nothing is logged but the names and the id; the audit trail records `mcp-token.mint` with ids only.

Check, without seeing any value:

```sh
scripts/eri-admin token-status
```

## 2. Put it in the environment

In the stack's `.env` (not in git), the variable of the table above, with the value of the file; then recreate only the MCP
service:

```sh
# .env:  BRAIN_REST_TOKEN_MCP_BRAIN=<the value>
docker compose up -d eri-mcp            # split setup: also `eri-mcp-coding` for the coding preset
```

Check: a tool call from your client works and `scripts/eri-admin token-status` now shows a `last_used` for the slot. Remove the file from the host once the value is in `.env` (or keep it only in your secret store).

A probe that the narrowing holds (from a container on the stack network, with the value in `$T`):

```sh
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $T" http://eri-brain-api:8050/v1/admin/instance   # 403
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $T" 'http://eri-brain-api:8050/v1/memories/?user_id=<a user>'  # 200
```

## 3. Rotate (every 75 days, or at once if you suspect a leak)

Each preset has two slots (`a` and `b`), so there is never a moment without a valid token and nothing else needs editing:

1. `scripts/eri-admin mint-token --preset brain` (it picks the free slot).
2. Replace the value in `.env`, `docker compose up -d eri-mcp`, run a tool call.
3. `scripts/eri-admin revoke-token mcp-brain-a` (the old slot). A token cached by a service dies within one minute.

If you suspect a leak: do step 3 first. The MCP then answers `401` until step 2; that is the point.

## Roll back to the old variable

Unset (or empty) the dedicated variable in `.env` and recreate the MCP: it uses `BRAIN_REST_TOKEN` again, byte for byte as
before. The preset rows can stay (they expire) or be revoked with `revoke-token`.

## What it does not do

It does not narrow **whose** data the MCP can reach: the MCP serves several people, so a stolen preset token still reads and
writes every person's memories, journal, tasks, CRM and documents through the allowed routes. Per-person narrowing needs
[stage 3 of the service-token plan](../dev/service-token-narrowing.md). What it removes is the rest of the service
credential's reach, and it makes each MCP's credential separately revocable, expiring and visible in `last_used_at`.

## Adding a tool to an MCP

A new tool that calls a new route fails `tests/test_rest_auth_presets.py` (it reads the MCP sources) until the route is added
to the preset list in `shared/rest_auth.py` (`_BRAIN_RULES` / `_CODING_RULES`) and to the table in the analysis note.
