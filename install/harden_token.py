# SPDX-License-Identifier: MPL-2.0
"""Helper of install/harden.sh, run INSIDE the containers (stdin, standard library only).

    docker compose exec -T eri-brain-api python - verify < install/harden_token.py
    docker compose exec -T eri-brain-api python - mint   < install/harden_token.py
    docker compose exec -T eri-brain-api python - probe-mem0 < install/harden_token.py
    docker compose exec -T eri-brain-api python - probe-rag  < install/harden_token.py
    docker compose exec -T brain-assist python - probe-peer < install/harden_token.py
    docker compose exec -T eri-mcp python - probe-mcp < install/harden_token.py

verify      is the service token of this container (BRAIN_REST_TOKEN) a valid,
            never-expiring, scope-`all` row of mcp_tokens? Prints valid/invalid.
mint        creates the service token `internal-services` (scope all, no expiry)
            through the API and prints it ON STDOUT, once: the caller captures
            it in a shell variable and writes it to .env. Nothing else prints it.
probe-*     real requests with and without the bearer, meant for REST_AUTH_MODE=enforce.

Never prints a token except `mint`; error bodies are not echoed.
"""
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

REST = os.environ.get("BRAIN_REST_TOKEN", "")
ADMIN = os.environ.get("BRAIN_ADMIN_TOKEN", "")
API = "http://127.0.0.1:8050"
# Piped to `python -` inside a container: no __file__, no brain_core to import, so the fallback
# of compat_env (SPEC 947.2.1) is spelled out here. Old names are still accepted.
MEM0 = (os.environ.get("ERI_BRAIN_API_URL") or os.environ.get("MEM0_API_URL")  # compat:old-name
        or os.environ.get("MEM0_API") or "http://eri-brain-api:8050").rstrip("/")  # compat:old-name
RAG = "http://eri-rag-api:8771"


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers or {}))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw, status = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except (urllib.error.URLError, OSError) as e:
        return 0, type(e).__name__
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, None


def verify():
    if not REST:
        print("invalid")
        return 1
    h = hashlib.sha256(REST.encode()).hexdigest()
    status, body = http("POST", f"{API}/v1/mcp-tokens/verify", {"token_hash": h})
    ok = status == 200 and isinstance(body, dict) and body.get("valid") and body.get("user_scope") == "all"
    print("valid" if ok else "invalid")
    return 0 if ok else 1


def mint():
    status, body = http("POST", f"{API}/v1/mcp-tokens/",
                        {"name": "internal-services", "user_scope": "all", "expires_days": 0},
                        {"X-Admin-Token": ADMIN})
    if status == 409:
        print("a token named internal-services already exists (and is not the one in .env)", file=sys.stderr)
        return 3
    if status != 200 or not isinstance(body, dict) or not str(body.get("token", "")).startswith("sbmcp_"):
        print(f"cannot create the service token: HTTP {status}", file=sys.stderr)
        return 1
    if body.get("expires_at"):
        print("the service token would expire: refusing it", file=sys.stderr)
        return 1
    print(body["token"])
    return 0


def _checks(items):
    bad = 0
    for label, got, want in items:
        good = got == want
        bad += 0 if good else 1
        print(("ok   " if good else "FAIL ") + f"{label}: HTTP {got}" + ("" if good else f" (wanted {want})"))
    return 1 if bad else 0


def probe_mem0():
    bearer = {"Authorization": f"Bearer {REST}"}
    # /v1/internal/settings/ingest answers only to a service credential: the
    # sharpest route to prove that the bearer is what lets internal traffic in.
    return _checks([
        ("eri-brain-api /health without a token", http("GET", f"{API}/health")[0], 200),
        ("eri-brain-api sensitive route without a token", http("GET", f"{API}/v1/internal/settings/ingest")[0], 401),
        ("eri-brain-api sensitive route, wrong token", http("GET", f"{API}/v1/stats",
                                                    headers={"Authorization": "Bearer sbmcp_not-a-real-token"})[0], 401),
        ("eri-brain-api service route with the service token", http("GET", f"{API}/v1/internal/settings/ingest",
                                                              headers=bearer)[0], 200),
    ])


def probe_rag():
    bearer = {"Authorization": f"Bearer {REST}"}
    return _checks([
        ("eri-rag-api route without a token", http("GET", f"{RAG}/v1/ingest-status")[0], 401),
        ("eri-rag-api route with the service token", http("GET", f"{RAG}/v1/ingest-status", headers=bearer)[0], 200),
    ])


def probe_peer():
    return _checks([
        ("brain-assist -> eri-brain-api with its service token",
         http("GET", f"{MEM0}/v1/internal/settings/ingest", headers={"Authorization": f"Bearer {REST}"})[0], 200),
    ])


def probe_mcp():
    """The MCP listener answers like a server that checks tokens: 401 without one and with a wrong one, a
    handshake with the service token (a registered scope-`all` token is a valid MCP token). Runs in the
    eri-mcp container, against its first configured listener (brain 8766, else coding 8767)."""
    first = (os.environ.get("MCP_ENDPOINTS") or "brain,coding").replace(" ", ",").split(",")[0].strip() or "brain"
    url = f"http://127.0.0.1:{8767 if first == 'coding' else 8766}/mcp"
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "install", "version": "0"}}}
    accept = {"Accept": "application/json, text/event-stream"}

    def post(token):
        h = dict(accept)
        if token:
            h["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=json.dumps(init).encode(), method="POST",
                                     headers=dict(h, **{"Content-Type": "application/json"}))
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except (urllib.error.URLError, OSError):
            return 0
    return _checks([
        (f"eri-mcp ({first}) without a token", post(""), 401),
        (f"eri-mcp ({first}) with a wrong token", post("sbmcp_not-a-real-token"), 401),
        (f"eri-mcp ({first}) handshake with the service token", post(REST), 200),
    ])


CMDS = {"verify": verify, "mint": mint, "probe-mem0": probe_mem0, "probe-rag": probe_rag, "probe-peer": probe_peer,
        "probe-mcp": probe_mcp}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name not in CMDS:
        sys.exit(f"usage: python - {{{'|'.join(CMDS)}}} < harden_token.py")
    sys.exit(CMDS[name]())
