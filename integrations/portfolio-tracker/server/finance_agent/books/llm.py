# SPDX-License-Identifier: MPL-2.0
"""The model hook of the classification (docs/dev/eri-finance-settings.md section 3.3): an OpenAI-compatible chat call to the LOCAL gateway.

The service has no model client of its own today: this is a small one, off unless configured (`FINANCE_BOOKS_LLM_URL`, `FINANCE_BOOKS_LLM_MODEL`,
`FINANCE_BOOKS_LLM_KEY_FILE`) AND the operator declares the URL to be the local gateway (`FINANCE_BOOKS_LLM_LOCAL=1`, SPEC 73.9): a cloud model
never sees a movement. What goes out: merchant KEYS, a direction, an amount BAND and the closed category list; never an exact amount, an account,
a date or a description. What comes back is a STRICT JSON document (schema below); every item is validated field by field and anything outside the
contract is discarded. The model only SUGGESTS: `plan/categoriser.suggest` applies the 0.6 threshold and the person decides."""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Tuple

log = logging.getLogger("finance-agent.books.llm")
_ON = ("1", "true", "yes", "on")
MAX_WHY = 200

SCHEMA: Dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["key", "category", "confidence", "rationale"],
        "properties": {"key": {"type": "string"}, "category": {"type": "string"},
                       "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                       "runner_up": {"type": "string"}, "rationale": {"type": "string", "maxLength": MAX_WHY}}}}}}

SYSTEM = (
    "You sort bank movements into the person's own categories. You are given merchant keys, a direction (in or out), an amount band and the "
    "closed list of categories with a short description each. Choose, for every key, exactly one category from the list, or the closest one with a "
    "low confidence when you are not sure. Never invent a category. Never answer with a name that is not in the list. Give a confidence between 0 "
    "and 1, an optional runner-up from the same list, and one short sentence of reasoning (at most 200 characters) that uses only the merchant "
    "key. Answer with a single JSON object that matches the schema and nothing else."
)


def validate_items(raw: str, asked: List[str], categories: List[str]) -> List[Dict[str, Any]]:
    """Parse the model's text and keep ONLY the items that obey the contract. A document that is not the contract yields nothing."""
    s = (raw or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    try:
        doc = json.loads(s)
    except ValueError:
        return []
    if not isinstance(doc, dict) or set(doc) != {"items"} or not isinstance(doc["items"], list):
        return []
    cats = {c.lower(): c for c in categories}
    want = set(asked)
    out: List[Dict[str, Any]] = []
    seen = set()
    for it in doc["items"]:
        if not isinstance(it, dict) or not {"key", "category", "confidence", "rationale"} <= set(it) or set(it) - {"key", "category", "confidence", "runner_up", "rationale"}:
            continue
        if not all(isinstance(it[k], str) for k in ("key", "category", "rationale")) or isinstance(it["confidence"], bool) \
                or not isinstance(it["confidence"], (int, float)) or not 0 <= it["confidence"] <= 1:
            continue
        if it["key"] not in want or it["key"] in seen or it["category"].strip().lower() not in cats or len(it["rationale"]) > MAX_WHY:
            continue
        ru = it.get("runner_up", "")
        if not isinstance(ru, str) or (ru and ru.strip().lower() not in cats):
            continue
        seen.add(it["key"])
        out.append({"key": it["key"], "category": cats[it["category"].strip().lower()], "confidence": float(it["confidence"]),
                    "runner_up": cats.get(ru.strip().lower(), ""), "rationale": it["rationale"]})
    return out


class LocalLlm:
    """The callable `plan/categoriser.suggest` expects: `await llm({"categories": [...], "items": [...]}) -> rows`."""

    def __init__(self, url: str, model: str, key: str = "", timeout: float = 15.0, transport: Any = None):
        self.url, self.model, self.key, self.timeout, self._transport = url.rstrip("/"), model, key, timeout, transport
        self.calls = 0

    async def __call__(self, payload: Mapping[str, Any]) -> List[Dict[str, Any]]:
        import httpx
        cats = [c["name"] for c in payload["categories"]]
        asked = [i["key"] for i in payload["items"]]
        body = {"model": self.model, "temperature": 0, "messages": [{"role": "system", "content": SYSTEM},
                                                                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "category_suggestions", "strict": True, "schema": SCHEMA}}}
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        self.calls += 1
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as c:
                r = await c.post(self.url + "/chat/completions", json=body, headers=headers)
            if r.status_code != 200:
                log.warning("books llm answered %s", r.status_code)
                return []
            msg = r.json()["choices"][0]["message"]
            text = msg.get("content") or ""
        except Exception as e:  # noqa: BLE001 - never echo the URL, the key or the body
            log.warning("books llm call failed (%s)", type(e).__name__)
            return []
        return validate_items(text, asked, cats)


def configured(env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Tuple[Optional[LocalLlm], bool]:
    """(client or None, is_local). Not configured, or not declared local: no model is used at all."""
    e = os.environ if env is None else env
    url, model = (e.get("FINANCE_BOOKS_LLM_URL") or "").strip(), (e.get("FINANCE_BOOKS_LLM_MODEL") or "").strip()
    if not url or not model:
        return None, False
    local = (e.get("FINANCE_BOOKS_LLM_LOCAL") or "").strip().lower() in _ON
    if not local:
        return None, False
    key = ""
    kf = (e.get("FINANCE_BOOKS_LLM_KEY_FILE") or "").strip()
    if kf:
        try:
            key = open(kf, encoding="utf-8").read().strip()
        except OSError:
            key = ""
    return LocalLlm(url, model, key, transport=transport), True
