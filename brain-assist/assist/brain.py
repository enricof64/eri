# SPDX-License-Identifier: MPL-2.0
"""Client towards eri-brain-api and eri-rag-api with the service token.

RULE (SPEC 1.1): an explicit `user_id` is ALWAYS passed here, already checked
against the app token's scope. The service token sees everything: it is the
caller (gateway, tools) that must have done `principal.ensure(uid)`
before getting here. No function in this module has a default
user_id, on purpose.
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from . import http, spaces, warmcache
from .config import settings
from .errors import ApiError


def _h() -> dict:
    tok = settings().brain_rest_token
    return {"Authorization": f"Bearer {tok}"} if tok else {}


# Stage 1 of docs/dev/service-token-narrowing.md. With BRAIN_REST_TOKEN_RO set, DATA-PLANE reads carry that
# read-only token (the core refuses writes made with it). Allowlist, not denylist: anything not listed keeps the
# full token, because a non-"service" actor sees less on several routes (`/v1/users/` returns a redacted registry,
# `/v1/internal/*` and the rag job queues are closed, work-space calls need the service narrowing header).
# `_RO_READ_POSTS` mirrors shared/rest_auth.py: the POST routes that only search.
_RO_READ_POSTS = ("/v1/memories/search", "/v1/ask", "/v1/search", "/v1/documents/query")
_RO_READ_GETS = ("/v1/memories", "/v1/journal", "/v1/today", "/v1/calendar", "/v1/crm", "/v1/location",
                 "/v1/sources", "/v1/document")


def _is_read(method: str, url: str) -> bool:
    path = "/" + url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0].strip("/")
    m = method.upper()
    if m == "POST":
        return path in _RO_READ_POSTS
    return m in ("GET", "HEAD") and any(path == p or path.startswith(p + "/") for p in _RO_READ_GETS)


def _h_for(method: str, url: str, narrowed: bool = False) -> dict:
    """Authorization header for one call: the read-only token for data reads when it is configured and valid, else
    the full one. `narrowed`: the call carries a work-space header, a privilege of the full service token."""
    s = settings()
    ro = s.brain_rest_token_ro
    if (ro and not narrowed and ro != s.brain_rest_token and ro.startswith("sbmcp_")
            and _is_read(method, url)):
        return {"Authorization": f"Bearer {ro}"}
    return _h()


def _wants_sensitive(method: str, url: str, kw: Dict[str, Any]) -> bool:
    """A call that reads (`include_sensitive`) or edits a note that may be sensitive: only the dedicated credential passes."""
    params = kw.get("params")
    if isinstance(params, dict) and str(params.get("include_sensitive", "")).lower() == "true":
        return True
    return method.upper() == "PATCH" and "/v1/crm/notes/" in url


def _named_users(kw: Dict[str, Any]) -> List[str]:
    """The `user_id` / `user_ids` a call names, in its query or JSON body."""
    out: List[str] = []
    for src in (kw.get("params"), kw.get("json")):
        if isinstance(src, dict):
            if src.get("user_id"):
                out.append(str(src["user_id"]))
            many = src.get("user_ids")
            if isinstance(many, (list, tuple)):
                out.extend(str(u) for u in many if u)
    return out


async def _req(method: str, url: str, *, timeout: float = 15.0, **kw) -> Any:
    # SPEC §53: work-space data is reachable only inside its space, also for
    # the service token (eri-brain-api / rag-api `Actor.deny`): spaces.header_for.
    space_h = spaces.header_for(_named_users(kw))
    headers = {**_h_for(method, url, narrowed=bool(space_h)), **space_h}
    assist = settings().brain_rest_token_assist
    if assist and not space_h and _wants_sensitive(method, url, kw):
        headers["Authorization"] = f"Bearer {assist}"
    try:
        r = await http.client().request(method, url, headers=headers, timeout=timeout, **kw)
        if (r.status_code == 403 and r.headers.get("X-Error-Code") == "auth.service_only"
                and _h() and headers.get("Authorization") != _h()["Authorization"]):
            # a read route that turned out to be service-only: once, with the full token (never for writes: those
            # never carry the read-only one)
            r = await http.client().request(method, url, headers={**headers, **_h()}, timeout=timeout, **kw)
    except httpx.TimeoutException:
        raise ApiError(504, "upstream.timeout", f"timeout calling {url.split('/v1/')[-1]}")
    except httpx.HTTPError as e:
        raise ApiError(502, "upstream.unreachable", f"{type(e).__name__}")
    if r.status_code == 404:
        raise ApiError(404, "not_found", "not found upstream")
    if r.status_code >= 400:
        err = ApiError(502 if r.status_code >= 500 else r.status_code,
                       "upstream.error", f"upstream HTTP {r.status_code}")
        # eri-brain-api's own code (`calendar.read_only`...), for callers that can act on it; the message stays as is
        # (`calendar_linked` compares it).
        err.upstream_code = r.headers.get("X-Error-Code") or ""
        raise err
    try:
        return r.json()
    except ValueError:
        return {"raw": r.text}


def _m(path: str) -> str:
    return f"{settings().mem0_api}{path}"


# ── Registro utenti (nomi visualizzati, tipo) ───────────────────────────────
_REG: Dict[str, Any] = {"exp": 0.0, "users": {}, "primary": "", "stamp": None, "chk": 0.0}
_STAMP_EVERY = 5.0   # seconds between cheap "did the registry change?" probes


async def _registry_stamp() -> Optional[str]:
    """eri-brain-api's fingerprint of the names in the registry (None when it cannot be had: old server, down)."""
    try:
        d = await _req("GET", _m("/v1/internal/users/stamp"), timeout=3)
        s = d.get("stamp") if isinstance(d, dict) else None
        return str(s) if s else None
    except Exception:
        return None


async def registry() -> Dict[str, Any]:
    now = time.time()
    if _REG["exp"] > now:
        # A rename made elsewhere (admin edit in eri-brain-api) must show at once, not after the 600 s TTL: probe a cheap
        # stamp at most every few seconds and re-read when it moved.
        if now >= _REG.get("chk", 0.0):
            _REG["chk"] = now + _STAMP_EVERY
            st = await _registry_stamp()
            if st is None or _REG.get("stamp") in (None, st):
                if _REG.get("stamp") is None:
                    _REG["stamp"] = st
                return _REG
        else:
            return _REG
    try:
        st = await _registry_stamp()
        d = await _req("GET", _m("/v1/users/"), timeout=5)
        _REG["users"] = {u["user_id"]: u for u in d.get("results", [])}
        _REG["primary"] = d.get("primary") or ""
        _REG["stamp"] = st
        _REG["chk"] = time.time() + _STAMP_EVERY
        _REG["exp"] = time.time() + 600
    except ApiError:
        _REG["exp"] = time.time() + 30   # keep the old one, retry shortly
    return _REG


async def group_members(group: str) -> Optional[set]:
    """Active people who are members of the shared account `group`, from eri-brain-api's service-only
    `/v1/internal/groups/{group}/members` (the registry above shows memberships per caller only). None when it
    cannot be known (route missing, token refused, eri-brain-api down): callers fail closed (SPEC 447)."""
    try:
        d = await _req("GET", _m(f"/v1/internal/groups/{group}/members"), timeout=5)
        return {str(u) for u in d.get("members") or []}
    except (ApiError, AttributeError, TypeError):
        return None


def reset_cache() -> None:
    _REG.update({"exp": 0.0, "users": {}, "primary": "", "stamp": None, "chk": 0.0})
    _PERSONA.clear()
    _INTEG.clear()
    _CONNECTORS.update(exp=0.0, data={})


# ── Connector states for the system prompt (SPEC §114) ──────────────────────
# The same data /v1/integrations reads, cached like the persona: it is in the
# system prompt (prompt cache), so it must not change between turns unless the
# configuration does. On a failure the last good answer is kept.
_INTEG: Dict[str, tuple] = {}
INTEG_TTL_S = 600.0


async def integrations_status(user_id: str) -> Dict[str, Any]:
    hit = _INTEG.get(user_id)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        d = await _req("GET", _m("/v1/internal/integrations"), params={"user_id": user_id}, timeout=3)
        data = d if isinstance(d, dict) else {}
        _INTEG[user_id] = (time.time() + INTEG_TTL_S, data)
    except ApiError:
        data = hit[1] if hit else {}
        _INTEG[user_id] = (time.time() + 60, data)      # keep the old one, retry soon
    return data


# ── Connector catalogue and the secret card's save route (docs/design/2026-11-17-conversational-setup.md) ──
# The brain-assist image does not carry the connector registry (SPEC §85): the field schema of a card comes from
# eri-brain-api, which is the one place that knows it. Cached like the persona.
_CONNECTORS: Dict[str, Any] = {"exp": 0.0, "data": {}}


async def connectors_catalog() -> Dict[str, Any]:
    if _CONNECTORS["exp"] > time.time():
        return _CONNECTORS["data"]
    try:
        d = await _req("GET", _m("/v1/connectors"), timeout=5)
        data = d.get("connectors") if isinstance(d, dict) else None
        if isinstance(data, dict):
            _CONNECTORS.update(exp=time.time() + 600, data=data)
    except ApiError:
        _CONNECTORS["exp"] = time.time() + 30          # keep the last good one, retry soon
    return _CONNECTORS["data"]


async def connector_is_set(user_id: str, service: str, shared: bool) -> Dict[str, bool]:
    """{field: True} for the secret fields already stored (a masked listing: never a value)."""
    try:
        path = f"/v1/services/{quote(service)}" if shared else f"/v1/users/{quote(user_id)}/services"
        d = await _req("GET", _m(path), timeout=5)
    except ApiError:
        return {}
    cfg = d.get("config") if shared else ((d.get("services") or {}).get(service) or {}).get("config")
    return {k: True for k, v in (cfg or {}).items() if v}


async def connect_service(user_id: str, service: str, shared: bool, config: Dict[str, str],
                          instance: str = "") -> Dict[str, Any]:
    """Save-and-verify (eri-brain-api `…/connect`). The answer is the closed outcome and nothing else."""
    body: Dict[str, Any] = {"config": config}
    if instance:
        body["instance"] = instance
    path = f"/v1/services/{quote(service)}/connect" if shared \
        else f"/v1/users/{quote(user_id)}/services/{quote(service)}/connect"
    return await _req("POST", _m(path), timeout=40, json=body)


# ── Persona (L3 'l3-persona' memory of each user) ───────────────────────────
_PERSONA: Dict[str, tuple] = {}


def persona_negative_ttl_s() -> float:
    """How long an EMPTY persona (eri-brain-api down, or none written yet) is remembered:
    `PERSONA_NEGATIVE_TTL_S`, default 45 s. A failure must never stick for the 6 h of a real persona."""
    try:
        return max(0.0, float(os.getenv("PERSONA_NEGATIVE_TTL_S", "45")))
    except ValueError:
        return 45.0


async def persona(user_id: str) -> str:
    hit = _PERSONA.get(user_id)
    if hit and hit[0] > time.time():
        return hit[1]
    text = ""
    try:
        d = await _req("POST", _m("/v1/memories/search/"), timeout=5,
                       json={"query": "persona", "user_id": user_id, "limit": 1,
                             "tags": ["l3-persona"]})
        res = d.get("results") or []
        if res:
            text = (res[0].get("memory") or "").strip()
    except ApiError:
        pass
    # 6 h: the persona is regenerated at night, and must stay IDENTICAL across
    # turns because it sits in the system prompt (prefix cache). An empty result
    # (eri-brain-api failed, or no persona yet) is cached only for a short while.
    ttl = 6 * 3600 if text else persona_negative_ttl_s()
    if ttl > 0:
        _PERSONA[user_id] = (time.time() + ttl, text)
    else:
        _PERSONA.pop(user_id, None)
    return text


def persona_note_failure(user_id: str) -> None:
    """The caller gave up waiting for the persona (a timeout): remember the empty answer for a short while,
    so the next turns do not each pay the wait again. Never touches a persona that is already cached."""
    hit = _PERSONA.get(user_id)
    if hit and hit[0] > time.time():
        return
    try:
        ttl = max(0.0, float(os.getenv("PERSONA_NEGATIVE_TTL_S", "45")))
    except ValueError:
        ttl = 45.0
    if ttl > 0:
        _PERSONA[user_id] = (time.time() + ttl, "")


# ── Memorie / journal ───────────────────────────────────────────────────────
async def search_memories(query: str, user_id: str, limit: int = 6) -> List[dict]:
    d = await _req("POST", _m("/v1/memories/search/"), timeout=6,
                   json={"query": query, "user_id": user_id, "limit": limit})
    return d.get("results") or []


async def list_memories(user_id: str, limit: int = 50) -> List[dict]:
    d = await _req("GET", _m("/v1/memories/"), params={"user_id": user_id, "limit": limit})
    return (d.get("results") or [])[:limit]


async def add_memory(text: str, user_id: str, *, tags: Optional[List[str]] = None,
                     category: Optional[str] = None, infer: bool = True,
                     provenance: Optional[Dict[str, Any]] = None, source_ui: str = "brain-assist",
                     project: Optional[str] = None) -> Any:
    payload: Dict[str, Any] = {
        "messages": [{"role": "user", "content": text}], "user_id": user_id,
        "infer": infer, "tags": tags or ["brain-assist"],
        "metadata": {"source_ui": source_ui}}
    if provenance:
        # SPEC §166: where the fact comes from (eri-brain-api reads metadata.provenance)
        payload["metadata"]["provenance"] = {k: v for k, v in provenance.items() if v not in (None, "")}
    if category:
        payload["category"] = category
    if project:
        payload["project"] = project
    # infer=True runs mem0's LLM extraction: it can take seconds.
    return await _req("POST", _m("/v1/memories/"), timeout=60, json=payload)


async def journal_add(text: str, user_id: str, tags: Optional[List[str]] = None,
                      date: Optional[str] = None) -> Any:
    return await _req("POST", _m("/v1/journal/"), json={
        "text": text, "user_id": user_id, "tags": tags or ["brain-assist"],
        "source_ui": "brain-assist", "date": date})


async def journal_list(user_id: str, limit: int = 30) -> Any:
    return await _req("GET", _m("/v1/journal/"), params={"user_id": user_id, "limit": limit})


async def ask(query: str, user_id: str, *, include_shared: bool, limit: int = 8,
              timeout: float = 15.0) -> dict:
    return await _req("POST", _m("/v1/ask"), timeout=timeout, json={
        "query": query, "user_id": user_id, "limit": limit,
        "include_shared": include_shared})


async def today(user_id: str) -> Any:
    return await _req("GET", _m("/v1/today"), params={"user_id": user_id}, timeout=20)


# ── Calendario, contatti, posizione ─────────────────────────────────────────
async def calendar_events(user_id: str, start: Optional[str] = None,
                          end: Optional[str] = None, *, calendar: Optional[str] = None,
                          calendar_owner: Optional[str] = None) -> dict:
    """Events of every calendar `user_id` can read. `start`/`end`: a bare date or a date-time; an offset
    (`+02:00`, `Z`) is honoured, a value without one is read in eri-brain-api's zone. `calendar` + `calendar_owner`
    narrow the read to one calendar of one agenda (a calendar is identified by owner AND name)."""
    params = {"user_id": user_id}
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    if calendar:
        params["calendar"] = calendar
    if calendar_owner:
        params["calendar_owner"] = calendar_owner
    return await _req("GET", _m("/v1/calendar/events"), params=params, timeout=15)


async def calendar_get(user_id: str, uid: str) -> dict:
    """One event by UID (404 `not_found` when it does not exist)."""
    return await _req("GET", _m(f"/v1/calendar/events/{quote(uid, safe='')}"),
                      params={"user_id": user_id}, timeout=15)


async def calendar_create(user_id: str, fields: Dict[str, Any]) -> dict:
    """New event in `user_id`'s writable calendar (eri-brain-api picks it unless `calendar` [+ `calendar_owner`] is
    given). `uid` (optional) becomes the VEVENT UID; an existing one is a 409 `calendar.uid_exists`, never an overwrite."""
    warmcache.invalidate()          # SPEC §224: a write forgets the warm calendar reads
    try:
        return await _req("POST", _m("/v1/calendar/events"), json={**fields, "user_id": user_id},
                          timeout=20)
    finally:
        warmcache.invalidate()


async def calendar_update(user_id: str, uid: str, fields: Dict[str, Any]) -> dict:
    warmcache.invalidate()
    try:
        return await _req("PATCH", _m(f"/v1/calendar/events/{quote(uid, safe='')}"),
                          json={**fields, "user_id": user_id}, timeout=20)
    finally:
        warmcache.invalidate()


async def calendar_linked(user_id: str) -> Optional[bool]:
    """Has `user_id` a CalDAV calendar at all? False only when eri-brain-api says
    it is not configured (503, `_cal_pick_calendar`); None when unknown
    (eri-brain-api or Nextcloud unreachable): the caller then goes on as before."""
    try:
        await _req("GET", _m("/v1/calendar/calendars"), params={"user_id": user_id}, timeout=10)
    except ApiError as e:
        return False if e.message == "upstream HTTP 503" else None
    return True


async def calendar_calendars(user_id: str) -> dict:
    """The calendars `user_id` can read: `{calendars: [{name, url, owner}]}`."""
    return await _req("GET", _m("/v1/calendar/calendars"), params={"user_id": user_id}, timeout=10)


async def calendar_delete(user_id: str, uid: str) -> dict:
    """Delete one event of `user_id`'s own calendar (eri-brain-api checks the owner)."""
    warmcache.invalidate()
    try:
        return await _req("DELETE", _m(f"/v1/calendar/events/{quote(uid, safe='')}"),
                          params={"user_id": user_id}, timeout=20)
    finally:
        warmcache.invalidate()


async def contacts(user_id: str, query: str = "", limit: int = 20) -> dict:
    return await _req("GET", _m("/v1/crm/contacts"),
                      params={"user_id": user_id, "query": query, "limit": limit})


async def pim_commitment_propose(user_id: str, person_id: int, text: str, direction: str, due: str = "") -> dict:
    """A commitment for a contact. The service token writes it as `proposed` (source `agent`): only a person moves it to `open` in the CRM."""
    body: Dict[str, Any] = {"text": text, "direction": direction}
    if due:
        body["due"] = due
    return await _req("POST", _m(f"/v1/pim/people/{int(person_id)}/commitments"), params={"user_id": user_id}, json=body, timeout=15)


async def crm_create_contact(user_id: str, fields: Dict[str, Any]) -> dict:
    """A new Monica contact (`first_name`, `last_name`, `phone`, `email`, `birthdate`) for `user_id`."""
    return await _req("POST", _m("/v1/crm/contacts"), json={**fields, "user_id": user_id}, timeout=30)


async def crm_add_note(user_id: str, contact_id: int, body: str) -> dict:
    return await _req("POST", _m("/v1/crm/notes"), json={"contact_id": int(contact_id), "body": body, "user_id": user_id}, timeout=20)


async def crm_delete_note(user_id: str, note_id: int) -> dict:
    return await _req("DELETE", _m(f"/v1/crm/notes/{int(note_id)}"), params={"user_id": user_id}, timeout=20)


async def contact(user_id: str, contact_id: int, include_sensitive: bool = False) -> dict:
    """The contact detail. Notes tagged `sensibile` (SPEC §190.4) are left out
    unless `include_sensitive` — pass it only from `crm_privacy.sensitive_allowed`
    (owner, private 1:1 / own app) or from the Monica sync itself."""
    params: Dict[str, Any] = {"user_id": user_id}
    if include_sensitive:
        params["include_sensitive"] = "true"
    return await _req("GET", _m(f"/v1/crm/contacts/{int(contact_id)}"), params=params)


async def crm_legacy_ids(user_id: str, contact_id: int) -> dict:
    """Under which ids the indexed documents of a contact are keyed (`GET /v1/crm/contacts/{id}/legacy-ids`): the old CRM's id for
    `monica:<id>`, the contact's own id for `pim:<id>`. An older server answers 404 (ApiError): the caller decides."""
    return await _req("GET", _m(f"/v1/crm/contacts/{int(contact_id)}/legacy-ids"), params={"user_id": user_id}, timeout=10)


async def people_card(user_id: str, person_id: int) -> dict:
    """The person card of eri-brain-api (`GET /v1/people/{id}/card`: summary, last interaction, important info, is_self).
    404/502/503 (an older server, `CRM_BACKEND` not `pim`) reach the caller as `ApiError`: a card without them is still a card."""
    return await _req("GET", _m(f"/v1/people/{int(person_id)}/card"), params={"user_id": user_id}, timeout=10)


async def crm_patch_note(user_id: str, note_id: int, text: Optional[str] = None,
                         tags: Optional[List[str]] = None) -> dict:
    body: Dict[str, Any] = {"user_id": user_id}
    if text is not None:
        body["text"] = text
    if tags is not None:
        body["tags"] = tags
    return await _req("PATCH", _m(f"/v1/crm/notes/{int(note_id)}"), json=body, timeout=20)


async def location_current(user_id: str) -> dict:
    return await _req("GET", _m("/v1/location/current"), params={"user_id": user_id})


# ── Documenti (eri-rag-api) ──────────────────────────────────────────────
async def documents_search(query: str, user_id: str, limit: int = 8) -> dict:
    return await _req("POST", f"{settings().rag_api}/v1/search", timeout=20,
                      json={"query": query, "user_id": user_id, "limit": limit})


async def documents_search_in(query: str, user_ids: List[str], limit: int, source: str,
                              doc_id_prefixes: List[str], timeout: float = 20) -> dict:
    """Search restricted to doc ids under some prefixes (SPEC §21.6). The
    caller has already checked that every user id is readable."""
    return await _req("POST", f"{settings().rag_api}/v1/search", timeout=timeout,
                      json={"query": query, "user_id": user_ids[0], "user_ids": user_ids,
                            "limit": limit, "source": source,
                            "doc_id_prefixes": doc_id_prefixes})


async def documents_list(user_id: str, source: str, doc_id_prefix: Optional[str] = None,
                         timeout: float = 30) -> dict:
    """Indexed documents of one user and source. `doc_id_prefix` restricts
    them to a folder or one document (an older RAG ignores it and returns
    everything: callers filter again)."""
    params = {"user_id": user_id, "source": source}
    if doc_id_prefix:
        params["doc_id_prefix"] = doc_id_prefix
    return await _req("GET", f"{settings().rag_api}/v1/sources", timeout=timeout, params=params)


async def documents_enqueue(payload: Dict[str, Any]) -> dict:
    return await _req("POST", f"{settings().rag_api}/v1/jobs/ingest", timeout=30, json=payload)


async def documents_query(body: Dict[str, Any], timeout: float = 15.0) -> dict:
    """List or count indexed documents with whitelisted filters, no semantic
    search (`POST /v1/documents/query`). `body` already carries `user_id`/
    `user_ids` the caller has checked against the principal's scope."""
    return await _req("POST", f"{settings().rag_api}/v1/documents/query",
                      timeout=timeout, json=body)


async def document(doc_id: str, user_id: str, source: Optional[str] = None,
                   timeout: float = 15.0) -> dict:
    params = {"doc_id": doc_id, "user_id": user_id}
    if source:
        params["source"] = source
    return await _req("GET", f"{settings().rag_api}/v1/document", params=params, timeout=timeout)


async def rag_delete_source(doc_id: str, source: str, user_id: str) -> dict:
    """Remove ONE indexed source document (chunks + embeddings) of `user_id`."""
    return await _req("DELETE", f"{settings().rag_api}/v1/source/{quote(doc_id, safe='')}",
                      params={"source": source, "user_id": user_id}, timeout=30)


# ── Projects of a space (SPEC §51-§52), read/written AS the person ─────────
# eri-brain-api /v1/internal/spaces/…: the service token carries `as_user`, and
# eri-brain-api applies THAT person's membership rules (404 if they are not a
# member). The caller must have already authenticated the person (require_owner).

async def space_projects(space_id: str, user_id: str) -> List[dict]:
    d = await _req("GET", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects"),
                   params={"as_user": user_id}, timeout=15)
    return list((d or {}).get("projects") or [])


async def patch_space_project(space_id: str, project_id: str, user_id: str,
                              fields: Dict[str, Any]) -> dict:
    """PATCH a project of a space as the person (eri-brain-api applies their rules)."""
    return await _req("PATCH", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects/"
                                  f"{quote(project_id, safe='')}"),
                      params={"as_user": user_id}, json=fields, timeout=15)


async def set_project_link(space_id: str, project_id: str, user_id: str,
                           link: Dict[str, Any]) -> dict:
    return await _req("POST", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects/"
                                 f"{quote(project_id, safe='')}/links"),
                      params={"as_user": user_id}, json=link, timeout=15)


async def project_storage_sync(space_id: str, project_id: str, user_id: str, dry_run: bool = True) -> dict:
    """Counts of the Files grants the project's members get (`dry_run`) or just got: `{enabled, eligible, added, changed, removed, pending,
    conflicts}`. No names. As the person; they must be able to write the project's links."""
    return await _req("POST", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects/{quote(project_id, safe='')}/storage-sync"),
                      params={"as_user": user_id, "dry_run": "true" if dry_run else "false"}, timeout=30)


async def space_audit(space_id: str, user_id: str, action: str, target: str,
                      detail: Optional[Dict[str, Any]] = None) -> dict:
    """A row in the space's audit (SPEC §54.7), written by eri-brain-api as the
    person (who must be a member). Names only, never a secret."""
    return await _req("POST", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/audit"),
                      params={"as_user": user_id},
                      json={"action": action, "target": target, "detail": detail or {}}, timeout=8)


def _pm(space_id: str, project_id: str) -> str:
    return _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects/{quote(project_id, safe='')}/members")


async def project_members(space_id: str, project_id: str, user_id: str) -> dict:
    """Who is in one project of a space, and whether `user_id` may manage it (eri-brain-api, as the person)."""
    return await _req("GET", _pm(space_id, project_id), params={"as_user": user_id}, timeout=15)


async def set_project_member(space_id: str, project_id: str, user_id: str, who: str, role: str) -> dict:
    """Share ONE project with `who` (joins the space as a project-scoped member if needed)."""
    return await _req("PUT", f"{_pm(space_id, project_id)}/{quote(who, safe='')}",
                      params={"as_user": user_id}, json={"role": role, "join": True}, timeout=15)


async def remove_project_member(space_id: str, project_id: str, user_id: str, who: str) -> dict:
    return await _req("DELETE", f"{_pm(space_id, project_id)}/{quote(who, safe='')}",
                      params={"as_user": user_id}, timeout=15)


async def person_spaces(user_id: str) -> List[dict]:
    """The spaces of `user_id` (personal + work spaces they're a member of)."""
    d = await _req("GET", _m("/v1/internal/spaces"), params={"as_user": user_id}, timeout=15)
    return list((d or {}).get("spaces") or [])


async def create_space_project(space_id: str, user_id: str, body: Dict[str, Any]) -> dict:
    """Create a project in a space as the person."""
    return await _req("POST", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects"),
                      params={"as_user": user_id}, json=body, timeout=15)


async def project_faces(space_id: str, project_id: str, user_id: str) -> dict:
    """The stored faces of a project as the person (SPEC §846): `{faces, effective_faces, can_write, ...}`."""
    return await _req("GET", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects/"
                                f"{quote(project_id, safe='')}/faces"),
                      params={"as_user": user_id}, timeout=15)


async def set_project_faces(space_id: str, project_id: str, user_id: str, faces: List[str]) -> dict:
    """Replace the face set of a project as the person; the template of a face never applied before is applied (SPEC §846)."""
    return await _req("PUT", _m(f"/v1/internal/spaces/{quote(space_id, safe=':')}/projects/"
                                f"{quote(project_id, safe='')}/faces"),
                      params={"as_user": user_id}, json={"faces": list(faces)}, timeout=30)
