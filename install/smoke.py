# SPDX-License-Identifier: MPL-2.0
"""Post-install smoke checks, run INSIDE the containers by install.sh.

    docker compose exec -T brain-assist python - chat   < install/smoke.py
    docker compose exec -T brain-assist python - deep   < install/smoke.py
    docker compose exec -T eri-brain-api     python - embed  < install/smoke.py
    docker compose exec -T eri-brain-api     python - memory < install/smoke.py

Running inside the container tests what the services really use: the URL as
the container resolves it (host.docker.internal, a LAN name) and the key from
its environment. Nothing secret is printed: keys stay in the container's
environment and every error body is cut short and scrubbed of them.

Standard library only. One line per check: `ok …` or `FAIL …`; exit 1 on FAIL.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

SECRETS = [v for k, v in os.environ.items()
           if v and len(v) >= 8 and any(w in k for w in ("KEY", "TOKEN", "SECRET", "PASSWORD"))]


def clean(text):
    text = str(text)
    for s in SECRETS:
        text = text.replace(s, "***")
    return " ".join(text.split())[:300]


def call(method, url, body=None, headers=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers or {}))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    ms = int((time.monotonic() - t0) * 1000)
    try:
        return status, json.loads(raw or b"null"), ms
    except ValueError:
        return status, raw.decode("utf-8", "replace"), ms


def bearer(key):
    return {"Authorization": f"Bearer {key}"} if key else {}


def chat():
    base = os.environ.get("LITELLM_BASE", "").rstrip("/")
    model = os.environ.get("ASSIST_MODEL", "")
    status, body, ms = call("POST", f"{base}/chat/completions", {
        "model": model, "max_tokens": 400,
        "messages": [{"role": "user", "content": "Reply with the single word: ok"}],
    }, bearer(os.environ.get("LITELLM_KEY", "")), timeout=120)
    if status != 200:
        return f"FAIL chat model={model}: HTTP {status} {clean(body)}"
    try:
        msg = body["choices"][0]["message"]
        text = (msg.get("content") or msg.get("reasoning_content") or "").strip()
    except (KeyError, IndexError, TypeError):
        return f"FAIL chat model={model}: unexpected answer {clean(body)}"
    return f"ok chat model={model} {ms} ms: {clean(text)[:40]!r}"


def deep():
    status, body, ms = call("GET", "http://127.0.0.1:8000/health/deep", timeout=30)
    if status != 200 or not isinstance(body, dict):
        return f"FAIL brain-assist /health/deep: HTTP {status} {clean(body)}"
    llm = (body.get("checks") or {}).get("llm") or {}
    if llm.get("status") in (401, 403):
        return f"FAIL brain-assist: the model endpoint refuses the key (HTTP {llm['status']})"
    return (f"ok brain-assist /health/deep: {body.get('status')}"
            + (f" (degraded: {', '.join(body.get('degraded') or [])})" if body.get("degraded") else ""))


def embed():
    base = os.environ.get("EMBED_BASE_URL", "").rstrip("/")
    model = os.environ.get("EMBED_MODEL", "")
    # The same rule the services use (brain_core.embed_dims, SPEC §830.1): `dimensions`
    # only for models that accept it, and the fix spelled out when the width is wrong.
    ed = None
    try:
        sys.path.insert(0, "/app/packages")
        from brain_core import embed_dims as ed
        cfg = ed.load()
    except ImportError:
        cfg = None
    except Exception as e:  # noqa: BLE001 - EmbedConfigError: its message is the fix
        return f"FAIL embeddings: {' '.join(str(e).split())}"
    body = {"model": model, "input": "ERI install check"}
    if cfg is not None:
        body = cfg.apply(body)
    status, resp, ms = call("POST", f"{base}/embeddings", body, bearer(os.environ.get("EMBED_API_KEY", "")))
    if status != 200:
        extra = ""
        if "dimensions" in body and status in (400, 422):
            extra = (" The endpoint may not accept the `dimensions` parameter: set EMBED_DIMENSIONS_MODE=off "
                     "in .env if the model answers 1024 itself.")
        return f"FAIL embeddings model={model}: HTTP {status} {clean(resp)}.{extra}"
    try:
        vec = resp["data"][0]["embedding"]
        dims = len(vec)
    except (KeyError, IndexError, TypeError):
        return f"FAIL embeddings model={model}: unexpected answer {clean(resp)}"
    if cfg is not None:
        try:
            cfg.fit(vec)
        except ed.EmbedDimensionError as e:
            return f"FAIL embeddings {' '.join(str(e).split())}"
        note = " (truncated and normalised)" if dims != 1024 else (" (dimensions sent)" if "dimensions" in body else "")
        return f"ok embeddings model={model} 1024 dims{note}, {ms} ms"
    if dims != 1024:
        return (f"FAIL embeddings model={model}: {dims} dimensions, ERI needs 1024 "
                "(e.g. bge-m3). Choose another EMBED_MODEL before indexing anything.")
    return f"ok embeddings model={model} 1024 dims, {ms} ms"


def memory():
    """Write a memory verbatim (no LLM), find it again, delete it."""
    api = "http://127.0.0.1:8050"
    # The bearer too: with REST_AUTH_MODE=enforce the admin header alone is a 401.
    hdr = {"X-Admin-Token": os.environ.get("BRAIN_ADMIN_TOKEN", ""),
           "Authorization": "Bearer " + os.environ.get("BRAIN_REST_TOKEN", "")}
    user = os.environ.get("BRAIN_PRIMARY_USER", "") or "owner"
    marker = f"eri-install-check-{int(time.time())}"
    status, body, _ = call("POST", f"{api}/v1/memories/", {
        "messages": [{"role": "user", "content": f"Install check {marker}"}],
        "user_id": user, "infer": False, "tags": ["install-check"]}, hdr)
    if status != 200:
        return f"FAIL memory write (user={user}): HTTP {status} {clean(body)}"
    ids = [r.get("id") for r in (body or {}).get("results", []) if isinstance(r, dict) and r.get("id")]
    if not ids:
        return f"FAIL memory write (user={user}): nothing stored {clean(body)}"
    status, body, ms = call("POST", f"{api}/v1/memories/search/",
                            {"query": f"Install check {marker}", "user_id": user, "limit": 5}, hdr)
    found = status == 200 and any(r.get("id") in ids for r in (body or {}).get("results", []))
    for i in ids:
        call("DELETE", f"{api}/v1/memories/{i}?skip_trail=true", headers=hdr)
    if not found:
        return f"FAIL memory search did not find the test memory: HTTP {status} {clean(body)}"
    return f"ok memory write → search → delete (user={user}, search {ms} ms)"


CHECKS = {"chat": chat, "deep": deep, "embed": embed, "memory": memory}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name not in CHECKS:
        sys.exit(f"usage: python - {{{'|'.join(CHECKS)}}} < smoke.py")
    try:
        line = CHECKS[name]()
    except Exception as e:  # noqa: BLE001 - one readable line, never a traceback with env
        line = f"FAIL {name}: {type(e).__name__}: {clean(e)}"
    print(line)
    sys.exit(0 if line.startswith("ok") else 1)
