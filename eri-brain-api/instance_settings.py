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
                                     copy of the caller's env values.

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
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from brain_core import instance as spec


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class InstancePatch(BaseModel):
    values: Dict[str, Any]


class InstanceSeed(BaseModel):
    service: str = ""
    values: Dict[str, Any]


def make_router(*, get_pg_conn: Callable, any_actor, admin_only, require_service,
                get_registry: Callable[[], Mapping[str, Any]],
                audit: Optional[Callable[..., None]] = None) -> APIRouter:
    router = APIRouter()

    def load() -> Dict[str, Any]:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT value FROM brain_settings WHERE key=%s", (spec.STORE_KEY,))
                row = cur.fetchone()
        finally:
            conn.close()
        doc = (row[0] if row else None) or {}
        if isinstance(doc, str):
            try:
                doc = json.loads(doc)
            except ValueError:
                doc = {}
        if not isinstance(doc, dict):
            doc = {}
        doc.setdefault("values", {})
        doc.setdefault("seeded", {})
        return doc

    def save(doc: Dict[str, Any]) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_settings(key,value) VALUES(%s,%s) "
                            "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                            (spec.STORE_KEY, json.dumps(doc)))
            conn.commit()
        finally:
            conn.close()

    def seed(values: Mapping[str, Any], service: str) -> Dict[str, Any]:
        """Fill-if-absent. Returns the keys actually written."""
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

    @router.get("/v1/admin/instance")
    def admin_instance(act=Depends(admin_only)):
        doc = load()
        fields = spec.resolve(doc["values"])
        for k, f in fields.items():
            f["public"] = spec.BY_KEY[k].public
            f["seeded"] = doc["seeded"].get(k)
        reg = get_registry() or {}
        return {"fields": fields, "registry": registry_view(),
                "stt_prompt_preview": spec.stt_prompt(spec.values(doc["values"]), reg),
                "updated_by": doc.get("updated_by"), "updated_at": doc.get("updated_at"),
                "precedence": [spec.SOURCE_ENV, spec.SOURCE_STORED, spec.SOURCE_DEFAULT]}

    @router.patch("/v1/admin/instance")
    def patch_instance(req: InstancePatch, act=Depends(admin_only)):
        try:
            clean = spec.validate_patch(req.values)
        except spec.InvalidSetting as e:
            raise HTTPException(422, str(e), headers={"X-Error-Code": "instance.invalid"})
        doc = load()
        for k, v in clean.items():
            if v is None:
                doc["values"].pop(k, None)
            else:
                doc["values"][k] = v
            doc["seeded"].pop(k, None)
        doc["updated_by"] = (getattr(act, "user_id", "") or "").lower()
        doc["updated_at"] = _now()
        save(doc)
        if audit is not None:
            try:
                audit(act, "instance", "instance.update", keys=sorted(clean))
            except Exception:  # noqa: BLE001 — the change is made; audit never fails it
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
    return router


def effective(load: Callable[[], Dict[str, Any]], key: str, env: Optional[Mapping[str, str]] = None) -> Any:
    """One effective value for code inside eri-brain-api (e.g. STT_MODEL)."""
    try:
        stored = load()["values"]
    except Exception:  # noqa: BLE001
        stored = {}
    return spec.values(stored, env)[key]
