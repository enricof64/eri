# SPDX-License-Identifier: AGPL-3.0-only
"""LLM auto-tagging of documents (category and tags)."""

import json
import logging
import os
import re

import httpx

from ingest_core.config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL

log = logging.getLogger("ingest")

# Lightweight auto-tagging at ingest time. One cheap LLM classification per doc
# (title + first ~500 chars) → {category, tags}. Uses the same LLM client as the
# rest of the file; the model can be overridden (e.g. eri-gemma-12b via
# LiteLLM) with AUTOTAG_* env vars. Failures never block the ingest.
AUTOTAG_ENABLED   = os.getenv("AUTOTAG_ENABLED", "1").strip() not in ("0", "false", "no", "")

AUTOTAG_BASE_URL  = os.getenv("AUTOTAG_BASE_URL", LLM_BASE_URL)

AUTOTAG_MODEL     = os.getenv("AUTOTAG_MODEL",    LLM_MODEL)

AUTOTAG_API_KEY   = os.getenv("AUTOTAG_API_KEY",  LLM_API_KEY)

AUTOTAG_CATEGORIES = ("personal", "finance", "health", "homelab",
                      "work", "travel", "coding")

AUTOTAG_PROMPT = """You are a document classifier. Read the title and the beginning of a document and classify it.

Return ONLY a JSON object of the form:
{{"category": "<one of: personal|finance|health|homelab|work|travel|coding>", "tags": ["tag1", "tag2", "tag3"]}}

Rules:
- category MUST be exactly one of the allowed values.
- tags: 2-5 short lowercase keyword tags (single words or short phrases), no duplicates.
- Return the JSON object only, no other text.

Title: {title}

Document (excerpt):
{excerpt}

JSON object only:"""

async def auto_tag(text: str, title: str) -> tuple[list, str]:
    """Return (tags, category) for a document via one cheap LLM call.
    On any failure or unparsable output, returns ([], "") — the caller must
    treat empty results as 'no tagging' and proceed with the ingest anyway."""
    if not AUTOTAG_ENABLED:
        return [], ""
    excerpt = (text or "").strip()[:500]
    if len(excerpt) < 20:
        return [], ""
    prompt = AUTOTAG_PROMPT.format(title=(title or "")[:200], excerpt=excerpt)
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"{AUTOTAG_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {AUTOTAG_API_KEY}"},
                json={
                    "model": AUTOTAG_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    # keep headroom for reasoning models (content may be null otherwise)
                    "max_tokens": 2000,
                    "temperature": 0.0,
                    # Assigning a category from a 500-char excerpt is classification,
                    # not deliberation. llama-server runs --reasoning auto, which turns
                    # thinking ON regardless of the model template's own default, so
                    # without this gemma spent 351 tokens reasoning about an electricity
                    # bill. Measured 2026-07-28, identical call: 6.74s with thinking,
                    # 0.61s without — 11x, and it also removes the empty-content risk
                    # that auto_tag() can only handle by giving up on the document.
                    "chat_template_kwargs": {"enable_thinking": False},
                })
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            content = (msg.get("content") or msg.get("reasoning_content") or "").strip()
            if not content:
                log.warning(f"auto_tag empty LLM response for '{title}'")
                return [], ""
            content = re.sub(r'```json\s*|\s*```', '', content).strip()
            match = re.search(r'\{.*\}', content, re.DOTALL)
            if not match:
                log.warning(f"auto_tag no JSON object for '{title}'")
                return [], ""
            obj = json.loads(match.group())
            cat = str(obj.get("category") or "").strip().lower()
            if cat not in AUTOTAG_CATEGORIES:
                cat = ""
            raw_tags = obj.get("tags") or []
            tags = []
            if isinstance(raw_tags, list):
                seen = set()
                for t in raw_tags:
                    if not isinstance(t, str):
                        continue
                    t = t.strip().lower()
                    if t and t not in seen and len(t) <= 40:
                        seen.add(t)
                        tags.append(t)
                tags = tags[:5]
            return tags, cat
    except json.JSONDecodeError as e:
        log.warning(f"auto_tag JSON parse failed for '{title}': {e}")
        return [], ""
    except Exception as e:
        log.warning(f"auto_tag failed for '{title}': {e}")
        return [], ""
