# SPDX-License-Identifier: MPL-2.0
"""Sistema → Istanza: the install's own settings (brain_core/instance.py).

Routes
  GET   /v1/instance                 any signed-in caller: the PUBLIC values
                                     (assistant name, time zone, voice), as
                                     this service resolves them.
  GET   /v1/admin/instance           admin: every field with value, source
                                     (env | stored | default), the env var that
                                     pins it, plus what the registry says
                                     (owner, admins, household) and the STT
                                     sentence that results.
  PATCH /v1/admin/instance           admin: {"values": {key: value | null}};
                                     null forgets the saved value.
  GET   /v1/internal/instance        service token: saved values + household,
                                     so brain-assist resolves with ITS env.
  POST  /v1/internal/instance/seed   service token: one-shot, fill-if-absent
                                     copy of the caller's env values. A guarded
                                     key (live modes, allowlists) is refused.
  PUT   /v1/internal/instance/pins   service token: every field the caller's own
                                     environment sets, guarded ones included. A
                                     REPORT (row `instance_pins`): it replaces
                                     that service's previous one, is never read
                                     by resolve() and never written to `values`.
  GET   /v1/admin/mail/host-accounts admin: the mailboxes of the host's own mail
                                     config (asked to brain-assist), the only
                                     names the assistant-mailbox setting accepts.

PATCH of a GUARDED change (a mode that becomes `live`, a mailbox allowlist, a
shorter retention window…) answers 409 `instance.confirm_required` with a
one-time token and the word to type; the same PATCH repeated with
`confirm_token` and `confirm_text` is applied and audited as
`instance.guarded_change` with before/after. A field a service's environment
pins (`pinned_by`) is refused with 409 `instance.locked` when it is guarded.

Storage: brain_settings row `instance` =
  {"values": {key: value}, "seeded": {key: "<service>@<iso time>"},
   "updated_by": uid, "updated_at": iso}

The seed is the migration for existing installs: on start each service copies
the values its environment pins into the row, ONLY for keys not saved yet. The
environment keeps winning (so nothing changes in production), but the owner
finds the current values already in the dashboard and can drop the variables
from compose afterwards without any behaviour change.

Kept out of server.py like system_updates.py: server.py mounts make_router().
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from brain_core import instance as spec


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


PINS_KEY = "instance_pins"
CONFIRM_TTL_S = 120.0
_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
_PIN_KEYS = set(spec.BY_KEY) | {"modules." + m for m in spec.TOGGLEABLE} | {"modules.finance"}
#: fields whose names must come from the host (never typed): see host_accounts
_HOST_MAILBOX_KEYS = ("mail_assistant_accounts", "mail_accounts_enabled")


class InstancePatch(BaseModel):
    values: Dict[str, Any]
    confirm_token: Optional[str] = None
    confirm_text: Optional[str] = None


class InstancePins(BaseModel):
    service: str
    pins: Dict[str, Any]


class InstanceSeed(BaseModel):
    service: str = ""
    values: Dict[str, Any]


#: the mounted router, so other modules of this process (capabilities) read the saved values without a second store
_ROUTER: Optional[APIRouter] = None


def stored_and_pins() -> tuple:
    """(saved values, pin reports) as this process sees them; ({}, {}) before the router exists or on a DB error."""
    r = _ROUTER
    if r is None:
        return {}, {}
    try:
        return r.load_settings()["values"], r.load_pins()        # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return {}, {}


def _fetch_host_accounts() -> List[str]:
    """The mailbox names of the host's mail config, asked to brain-assist (the config lives in ITS container).
    503 when it cannot answer: the allowlist is never accepted unchecked."""
    import httpx
    from brain_api.tasks import ASSIST_URL, _assist_internal_token
    tok = _assist_internal_token()
    if not tok:
        raise HTTPException(503, "brain-assist is not reachable (no internal token)",
                            headers={"X-Error-Code": "instance.host_accounts_unavailable"})
    try:
        r = httpx.get(f"{ASSIST_URL}/v1/internal/mail/host-accounts", headers={"Authorization": f"Bearer {tok}"},
                      timeout=4.0)
        if r.status_code != 200:
            raise ValueError(r.status_code)
        names = (r.json() or {}).get("accounts") or []
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "brain-assist could not list the host mailboxes",
                            headers={"X-Error-Code": "instance.host_accounts_unavailable"})
    return sorted({str(n).strip().lower() for n in names if str(n).strip()})


def make_router(*, get_pg_conn: Callable, any_actor, admin_only, require_service,
                get_registry: Callable[[], Mapping[str, Any]],
                audit: Optional[Callable[..., None]] = None,
                host_accounts: Optional[Callable[[], List[str]]] = None,
                on_change: Optional[Callable[[], None]] = None) -> APIRouter:
    global _ROUTER
    router = APIRouter()
    _ROUTER = router
    host_accounts = host_accounts or (lambda: _fetch_host_accounts())     # late-bound: tests replace it
    # one-time confirmations: token -> {actor, changes, exp, word}. eri-brain-api is one process, so memory is enough
    # and there is no signing secret to add; a restart simply invalidates the pending ones (120 s anyway).
    pending: Dict[str, Dict[str, Any]] = {}

    def _read(key: str) -> Dict[str, Any]:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT value FROM brain_settings WHERE key=%s", (key,))
                row = cur.fetchone()
        finally:
            conn.close()
        doc = (row[0] if row else None) or {}
        if isinstance(doc, str):
            try:
                doc = json.loads(doc)
            except ValueError:
                doc = {}
        return doc if isinstance(doc, dict) else {}

    def _write(key: str, doc: Dict[str, Any]) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_settings(key,value) VALUES(%s,%s) "
                            "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                            (key, json.dumps(doc)))
            conn.commit()
        finally:
            conn.close()

    def load() -> Dict[str, Any]:
        doc = _read(spec.STORE_KEY)
        doc.setdefault("values", {})
        doc.setdefault("seeded", {})
        return doc

    def save(doc: Dict[str, Any]) -> None:
        _write(spec.STORE_KEY, doc)

    def load_pins() -> Dict[str, Dict[str, Any]]:
        """{service: {key: {env_var, value}}}: what each service's environment sets (a report, see internal_pins)."""
        try:
            doc = _read(PINS_KEY)
        except Exception:  # noqa: BLE001 — a DB hiccup shows no pins, never fails a page
            return {}
        return {svc: (d.get("pins") or {}) for svc, d in doc.items() if isinstance(d, dict)}

    def seed(values: Mapping[str, Any], service: str) -> Dict[str, Any]:
        """Fill-if-absent. Returns the keys actually written. A guarded key is refused: the seed is a service-token
        write, so it must not be a way around the confirmation."""
        refused = sorted(k for k in values if k in spec.BY_KEY and spec.BY_KEY[k].guard)
        if refused:
            raise HTTPException(422, f"guarded settings cannot be seeded: {', '.join(refused)}",
                                headers={"X-Error-Code": "instance.guarded_seed"})
        try:
            clean = spec.validate_patch({k: v for k, v in values.items() if v is not None})
        except spec.InvalidSetting as e:
            raise HTTPException(422, str(e))
        doc = load()
        written = {k: v for k, v in clean.items() if k not in doc["values"]}
        if written:
            stamp = f"{service or 'service'}@{_now()}"
            doc["values"].update(written)
            doc["seeded"].update({k: stamp for k in written})
            save(doc)
        return written

    def registry_view() -> Dict[str, Any]:
        reg = get_registry() or {}
        users = reg.get("users") or {}
        return {
            "owner": reg.get("primary") or "",
            "admins": sorted(u for u, d in users.items() if d.get("is_admin") and d.get("active")),
            "household": spec.household_names(reg),
        }

    @router.get("/v1/instance")
    def public_instance(act=Depends(any_actor)):
        try:
            stored = load()["values"]
        except Exception:  # noqa: BLE001 — DB hiccup: env + defaults still answer
            stored = {}
        vals = spec.values(stored)
        return {k: vals[k] for k in spec.PUBLIC_KEYS}

    def _field_meta(f: "spec.Field") -> Dict[str, Any]:
        return {"kind": f.kind, "choices": list(f.choices), "apply": f.apply, "page": f.page, "group": f.group,
                "guard": f.guard, "lo": f.lo, "hi": f.hi, "max_len": f.max_len, "ui": f.ui}

    def _pinned_by(key: str, pins: Mapping[str, Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for svc, rep in pins.items():
            p = rep.get(key) if isinstance(rep, Mapping) else None
            if isinstance(p, Mapping) and p.get("env_var"):
                out[svc] = {"env_var": str(p["env_var"]), "value": p.get("value")}
        return out

    def _view(doc: Dict[str, Any], pins: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
        fields = spec.resolve(doc["values"])
        for k, f in fields.items():
            fd = spec.BY_KEY[k]
            f["public"] = fd.public
            f["seeded"] = doc["seeded"].get(k)
            f.update(_field_meta(fd))
            by = _pinned_by(k, pins)
            f["pinned_by"] = by
            f["locked"] = f["source"] == spec.SOURCE_ENV or bool(by)
        mods = {m: _pinned_by("modules." + m, pins) for m in spec.TOGGLEABLE + ("finance",)}
        return {"fields": fields, "module_pins": {m: v for m, v in mods.items() if v},
                "toggleable_modules": list(spec.TOGGLEABLE),
                "readonly": {"ERI_MODULES": (os.getenv("ERI_MODULES") or "").strip(),
                             "SPACES_ENABLED": (os.getenv("SPACES_ENABLED") or "").strip()}}

    @router.get("/v1/admin/instance")
    def admin_instance(act=Depends(admin_only)):
        doc = load()
        reg = get_registry() or {}
        out = _view(doc, load_pins())
        out.update({"registry": registry_view(),
                    "stt_prompt_preview": spec.stt_prompt(spec.values(doc["values"]), reg),
                    "updated_by": doc.get("updated_by"), "updated_at": doc.get("updated_at"),
                    "precedence": [spec.SOURCE_ENV, spec.SOURCE_STORED, spec.SOURCE_DEFAULT]})
        return out

    @router.get("/v1/admin/mail/host-accounts")
    def admin_host_accounts(act=Depends(admin_only)):
        return {"accounts": host_accounts()}

    def _locked(clean: Mapping[str, Any], doc: Dict[str, Any], pins) -> None:
        """A change to something another service's environment pins is refused when it is guarded (a saved `live`
        next to a pinned `dry_run` would be a lie on the page); a module toggle is refused for the pinned module."""
        for k, v in clean.items():
            f = spec.BY_KEY[k]
            by = _pinned_by(k, pins)
            if f.guard and (by or spec.env_value(f, os.environ)[0] is not None):
                raise HTTPException(409, f"{k} is pinned by an environment variable",
                                    headers={"X-Error-Code": "instance.locked"})
            if k == "modules":
                old = doc["values"].get("modules") or {}
                for m, on in (v or {}).items():
                    if on != old.get(m) and _pinned_by("modules." + m, pins):
                        raise HTTPException(409, f"module {m} is pinned by an environment variable",
                                            headers={"X-Error-Code": "instance.locked"})

    def _check_mailboxes(clean: Mapping[str, Any]) -> None:
        for k in _HOST_MAILBOX_KEYS:
            names = [x for x in str(clean.get(k) or "").split(",") if x]
            if names:
                known = set(host_accounts())
                unknown = [n for n in names if n not in known]
                if unknown:
                    raise HTTPException(422, f"{k}: not a mailbox of this host: {', '.join(unknown)}",
                                        headers={"X-Error-Code": "instance.unknown_mailbox"})

    def _guarded_changes(clean: Mapping[str, Any], doc: Dict[str, Any]) -> List[Dict[str, Any]]:
        before = spec.values(doc["values"])
        out = []
        for k, v in clean.items():
            new = spec.BY_KEY[k].default if v is None else v
            if spec.needs_confirm(k, before[k], new):
                out.append({"key": k, "from": before[k], "to": new, "impact": f"tab.sistema.instance.guard.{k}"})
        return out

    @router.patch("/v1/admin/instance")
    def patch_instance(req: InstancePatch, act=Depends(admin_only)):
        try:
            clean = spec.validate_patch(req.values)
        except spec.InvalidSetting as e:
            raise HTTPException(422, str(e), headers={"X-Error-Code": "instance.invalid"})
        doc = load()
        _locked(clean, doc, load_pins())
        _check_mailboxes(clean)
        actor = (getattr(act, "user_id", "") or "").lower()
        asks = _guarded_changes(clean, doc)
        if asks:
            now = time.monotonic()
            for t in [t for t, d in pending.items() if d["exp"] < now]:
                pending.pop(t, None)
            want = {c["key"]: c["to"] for c in asks}
            word = spec.confirm_word(asks[0]["key"], asks[0]["to"]) if len(asks) == 1 else "confirm"
            rec = pending.get(req.confirm_token or "")
            fresh = bool(rec and rec["actor"] == actor and rec["changes"] == want and rec["exp"] >= now)
            if not (fresh and (req.confirm_text or "").strip().lower() == rec["word"]):
                if fresh:                       # right token, wrong typed word: ask again with the same token
                    code, token = "instance.confirm_required", req.confirm_token
                else:                           # no token, a stale one, another admin's or another change's
                    code = "instance.confirm_expired" if req.confirm_token else "instance.confirm_required"
                    token = secrets.token_urlsafe(24)
                    pending[token] = {"actor": actor, "changes": want, "exp": now + CONFIRM_TTL_S, "word": word}
                return JSONResponse(status_code=409, headers={"X-Error-Code": code},
                                    content={"error": code, "token": token, "word": word,
                                             "expires_in": int(CONFIRM_TTL_S), "changes": asks})
            pending.pop(req.confirm_token or "", None)
        before = spec.values(doc["values"])
        for k, v in clean.items():
            if v is None:
                doc["values"].pop(k, None)
            else:
                doc["values"][k] = v
            doc["seeded"].pop(k, None)
        doc["updated_by"] = actor
        doc["updated_at"] = _now()
        save(doc)
        after = spec.values(doc["values"])
        if audit is not None:
            try:
                changes = {k: {"from": before[k], "to": after[k]} for k in clean if before[k] != after[k]}
                audit(act, "instance", "instance.guarded_change" if asks else "instance.update",
                      keys=sorted(clean), changes=changes)
            except Exception:  # noqa: BLE001 — the change is made; audit never fails it
                pass
        if on_change is not None:
            try:
                on_change()
            except Exception:  # noqa: BLE001 — best effort (capabilities cache)
                pass
        return {"status": "saved", "keys": sorted(clean),
                "fields": spec.resolve(doc["values"])}

    @router.get("/v1/internal/instance")
    def internal_instance(act=Depends(require_service)):
        doc = load()
        return {"stored": doc["values"], **registry_view()}

    @router.post("/v1/internal/instance/seed")
    def internal_seed(req: InstanceSeed, act=Depends(require_service)):
        return {"seeded": sorted(seed(req.values, req.service))}

    @router.put("/v1/internal/instance/pins")
    def internal_pins(req: InstancePins, act=Depends(require_service)):
        """The pin REPORT of one service: replaces its previous report, touches nothing else."""
        svc = req.service.strip().lower()
        if not _SERVICE_RE.match(svc):
            raise HTTPException(422, "service: a short lowercase name")
        clean: Dict[str, Dict[str, Any]] = {}
        for k, p in req.pins.items():
            if k not in _PIN_KEYS or not isinstance(p, Mapping):
                continue
            var, val = str(p.get("env_var") or "").strip(), p.get("value")
            if not re.match(r"^[A-Z][A-Z0-9_]{2,63}$", var) or not isinstance(val, (str, int, float, bool)):
                continue
            clean[k] = {"env_var": var, "value": val}
        doc = _read(PINS_KEY)
        doc[svc] = {"pins": clean, "at": _now()}
        _write(PINS_KEY, doc)
        return {"pinned": sorted(clean)}

    def startup_seed(service: str = "eri-brain-api", env: Optional[Mapping[str, str]] = None) -> None:
        """eri-brain-api's own env (TZ, STT_MODEL…). Never fatal."""
        try:
            vals = spec.seed_values(os.environ if env is None else env)
            if vals:
                written = seed(vals, service)
                if written:
                    print(f"instance settings seeded from env: {sorted(written)}")
        except Exception as e:  # noqa: BLE001
            print(f"instance settings seed skipped: {e}")

    router.startup_seed = startup_seed          # type: ignore[attr-defined]
    router.load_settings = load                 # type: ignore[attr-defined]
    router.load_pins = load_pins                # type: ignore[attr-defined]
    return router


def effective(load: Callable[[], Dict[str, Any]], key: str, env: Optional[Mapping[str, str]] = None) -> Any:
    """One effective value for code inside eri-brain-api (e.g. STT_MODEL)."""
    try:
        stored = load()["values"]
    except Exception:  # noqa: BLE001
        stored = {}
    return spec.values(stored, env)[key]
