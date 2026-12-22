# SPDX-License-Identifier: MPL-2.0
"""The Paperless adapter of `DocumentReader` (SPEC 922.7). The ONLY access to Paperless is a read of the metadata of the documents an asset
links: title, dates, tag ids and the optional custom fields `amount` (monetary) and `due_date`. Attachments are never opened (no download,
no preview, no thumbnail: §844 stays). Opt-in: nothing is read unless the operator sets `FINANCE_ASSETS_PAPERLESS_URL` and
`FINANCE_ASSETS_PAPERLESS_TOKEN_FILE` (a host file; the token is never in the repository, a log or an error). A failure of any kind answers
«no reference», so the document reads «unavailable» and no screen breaks."""
from __future__ import annotations

import logging
import os
import re
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

import httpx

from .recon import DocRef, DocumentReader

log = logging.getLogger("finance-agent.assets.paperless")
ID = re.compile(r"^paperless:([0-9]{1,9})$")
MAX_IDS = 50
MONEY = re.compile(r"^(?:[A-Z]{3})?\s*(-?[0-9]+(?:\.[0-9]{1,2})?)$")


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _amount(v: Any) -> Optional[float]:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return round(float(v), 2)
    m = MONEY.match(str(v or "").strip())             # Paperless monetary fields are «EUR80.00»
    return round(float(m.group(1)), 2) if m else None


class PaperlessReader(DocumentReader):
    def __init__(self, base_url: str, token: str, amount_field: str = "amount", due_field: str = "due_date",
                 transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 8.0):
        self.base, self._token, self.amount_field, self.due_field = base_url.rstrip("/"), token, amount_field, due_field
        self._transport, self._timeout = transport, timeout

    async def refs(self, ids: Sequence[str]) -> Dict[str, DocRef]:
        nums = sorted({int(m.group(1)) for i in ids[:MAX_IDS] if (m := ID.match(str(i)))})
        if not nums:
            return {}
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout, headers={"Authorization": f"Token {self._token}", "Accept": "application/json"}) as c:
                fields = await c.get(self.base + "/api/custom_fields/", params={"page_size": 100})
                fields.raise_for_status()
                names = {int(f["id"]): str(f.get("name") or "") for f in (fields.json().get("results") or [])}
                r = await c.get(self.base + "/api/documents/", params={"id__in": ",".join(map(str, nums)), "page_size": len(nums),
                                                                       "fields": "id,title,created,tags,custom_fields"})
                r.raise_for_status()
                rows: List[Mapping[str, Any]] = r.json().get("results") or []
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            log.warning("paperless: documents unavailable (%s)", type(e).__name__)           # never the URL, the token or a body
            return {}
        out: Dict[str, DocRef] = {}
        for d in rows:
            try:
                cf = {names.get(int(x.get("field")), ""): x.get("value") for x in d.get("custom_fields") or []}
                out[f"paperless:{int(d['id'])}"] = DocRef(id=f"paperless:{int(d['id'])}", title=str(d.get("title") or "")[:200], day=_day(d.get("created")),
                                                          amount=_amount(cf.get(self.amount_field)), due_date=_day(cf.get(self.due_field)),
                                                          tags=tuple(str(t) for t in (d.get("tags") or [])[:20]))
            except (ValueError, KeyError, TypeError):
                continue
        return out


def from_env(env: Optional[Mapping[str, str]] = None) -> Optional[PaperlessReader]:
    """The reader the operator opted into, or None (the default)."""
    e = os.environ if env is None else env
    url, tf = (e.get("FINANCE_ASSETS_PAPERLESS_URL") or "").strip(), (e.get("FINANCE_ASSETS_PAPERLESS_TOKEN_FILE") or "").strip()
    if not url or not tf:
        return None
    try:
        with open(tf, encoding="utf-8") as fh:
            token = fh.read().strip()
    except OSError:
        return None
    return PaperlessReader(url, token, (e.get("FINANCE_ASSETS_PAPERLESS_AMOUNT_FIELD") or "amount").strip(), (e.get("FINANCE_ASSETS_PAPERLESS_DUE_FIELD") or "due_date").strip()) if token else None
