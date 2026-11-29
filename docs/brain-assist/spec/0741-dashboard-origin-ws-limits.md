## 741. Dashboard cross-origin refusal and WebSocket limits (audit 2026-11-29) (2026-11-29, branch `sec/s4-dashboard-ws`)

Audit 2026-11-29, findings 6.1 and 6.5. The dashboard's nginx injects the service/admin token into several proxies, so a
cross-site page needed no cookie. Not done here: SameSite of the oauth2-proxy cookie and the `/check` content type (server config
and mem0-api, other blocks).

### 741.1 Contract

- `mem0-dashboard/nginx.conf`: `/api/`, `/api/v1/ask/answer`, `/rag/`, `/api/agentmemory/` and `/voice/` return 403 when
  `$assist_cross_origin` (Origin present and different from Host), like `/assist/`. No Origin (same-origin GET, curl) passes.
  Note for operators: a web client served from ANOTHER origin that calls the dashboard port is now refused.
- brain-assist WebSocket: a `hello` that is not a JSON object gets `ws.hello_required` (no exception); a later non-object message gets
  `ws.bad_json`; open sockets are capped per profile (`ASSIST_WS_MAX_PER_USER`, 20; error `ws.too_many_connections`) and per peer
  address (`ASSIST_WS_MAX_PER_IP`, 200: high, because behind nginx all web users share one address; close 1013); the server starts
  uvicorn with `ws_max_size` = `ASSIST_WS_MAX_BYTES` (4 MiB; the apps send files in pieces of at most 1.4 MB of base64). The dictation
  socket gets the same hello check. Counters are released on every exit path.

### 741.2 Tests and what is verified

`mem0-dashboard/tests/nginx-cross-origin.test.mjs` (every token-injecting location has the refusal; the map decision table),
`brain-assist/tests/test_ws_limits.py` (malformed hello, non-object message, per-user and per-address caps with release, frame limit).
Both fail on the previous code. Not verified: a real nginx reload (`nginx -t` was not run on the file), real proxy address behaviour.
