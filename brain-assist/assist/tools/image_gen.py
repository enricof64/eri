# SPDX-License-Identifier: MPL-2.0
"""`generate_image`: ERI draws a picture on request (SPEC §711).

Backend-independent on purpose. The tool calls the OpenAI-compatible Images
API (`POST {base}/images/generations`) of whatever sits behind a model alias:
a local stable-diffusion.cpp behind llama-swap and LiteLLM, a cloud model the
person brought a key for, anything else that speaks that API. No provider is
hard-wired; the licence of a model is the installer's choice, not the code's.

- OFF by default: `IMAGE_GEN=on` and `IMAGE_MODEL=<LiteLLM alias>` turn it on.
  Not configured = the tool is not even offered (the prompt prefix does not move).
- Who: the people in `IMAGE_GEN_USERS` (CSV of user ids; empty = the installation's
  owner only). Nobody else is offered the tool and a forced call is refused.
- Cost: an alias registered as a paid model (`paid_models`), or flagged with
  `IMAGE_GEN_PAID=1` (a cloud alias LiteLLM knows but ERI's registry does not), needs
  the person's explicit «yes» in a LATER message (a draft + `confirm_id`, like the
  Paperless upload) and goes through the paid budget (`ensure_budget`/`record`).
- Editing (SPEC §711.4): with `IMAGE_EDIT_MODEL=<LiteLLM alias>` the same tool can edit or
  replicate a picture: `source_image` is `attached` (the photo the person sent with this turn)
  or the artifact id of a picture made earlier in the conversation. It calls the Images API
  `POST {base}/images/edits` (multipart, `image[]`), so the photo goes to that alias and nowhere
  else; a paid alias asks for the same «yes» as a generation. Any photo may be edited: what is
  asked is the person's own call. Not configured = the tool says so and generates nothing.
- Result: one HTML artifact per image (an `<img>` with a data URI, like python's
  charts), so every chat client already shows it. The caption says it is AI-generated.
- Safety: a closed set of sizes, `n` 1-2, a per-person hourly limit, one generation
  at a time, a size cap on what the backend sends, a format allowlist checked on the
  bytes, and a `url` answer is fetched only from the backend's own host or
  `IMAGE_GEN_URL_HOSTS`, with no redirects and the same cap.
- Audit: one log line per call (person, model, size, n, prompt LENGTH, outcome);
  never the prompt text.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import html
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends

from .. import authz, http, mail_rules
from ..auth import Principal, require_principal
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.image_gen")

NAME = "generate_image"
SIZES = ("1024x1024", "1344x768", "768x1344")
MAX_N = 2
MAX_PROMPT_CHARS = 2000
CAPTION_CHARS = 300
TITLE_PREFIX = "Image: "
DRAFT_TTL_S = 600
_FORMATS = {"png": "image/png", "jpeg": "image/jpeg", "jpg": "image/jpeg", "webp": "image/webp"}
_TRUE = ("1", "true", "yes", "on")
_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
ATTACHED = "attached"
_ART_ID = re.compile(r"art_[0-9a-f]{16}")
_DATA_URI = re.compile(r'src="data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)"')


# ── configuration (read at each call: tests and the admin change the environment) ──

def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(_env(name, str(default)))))
    except ValueError:
        return default


def enabled() -> bool:
    return _env("IMAGE_GEN", "off").lower() in _TRUE


# The alias of the call in progress: set by `using()` only after it was checked against
# `allowed_models()`, so `model()` is the configured default everywhere else.
_ACTIVE: contextvars.ContextVar = contextvars.ContextVar("image_gen_model", default="")


def _setting(key: str) -> str:
    """An image-model setting: environment > the value saved in the dashboard (System > Instance) > empty."""
    from .. import instance
    try:
        return str(instance.resolved().get(key) or "").strip()
    except Exception:  # noqa: BLE001 - an unreadable store means "not set", never a broken turn
        return ""


def default_model() -> str:
    return _setting("image_model")


def model() -> str:
    return _ACTIVE.get() or default_model()


class using:
    """`with using(alias):` makes `model()` answer `alias` (already validated) inside the block."""

    def __init__(self, alias: str):
        self.alias, self._tok = alias, None

    def __enter__(self):
        self._tok = _ACTIVE.set(self.alias)
        return self

    def __exit__(self, *exc):
        _ACTIVE.reset(self._tok)


def available() -> bool:
    """Configured: the flag is on and a model alias is named."""
    return enabled() and bool(default_model())


def edit_model() -> str:
    """The LiteLLM alias that edits pictures (`IMAGE_EDIT_MODEL`); empty = editing is off."""
    return _env("IMAGE_EDIT_MODEL")


def edit_available() -> bool:
    return enabled() and bool(edit_model())


def base_url() -> str:
    if _env("IMAGE_BASE_URL"):
        return _env("IMAGE_BASE_URL").rstrip("/")
    from ..config import settings
    return settings().litellm_base.rstrip("/")


def _api_key() -> str:
    """The key sent to the backend: `IMAGE_API_KEY`, or LiteLLM's own key when the
    backend IS LiteLLM. A custom base never receives LiteLLM's key."""
    if _env("IMAGE_API_KEY"):
        return _env("IMAGE_API_KEY")
    if _env("IMAGE_BASE_URL"):
        return ""
    from ..config import settings
    return settings().litellm_key


def timeout_s() -> int:
    return _int("IMAGE_GEN_TIMEOUT_S", 300, 10, 900)


def max_bytes() -> int:
    return _int("IMAGE_GEN_MAX_BYTES", 8 * 1024 * 1024, 64 * 1024, 40 * 1024 * 1024)


def max_per_hour() -> int:
    """Images per person per hour; 0 = no limit (the default). Environment > the value saved in
    the dashboard (System > Instance) > 0: the same rule as the other installation settings."""
    from .. import instance
    try:
        return max(0, int(instance.resolved()["image_gen_max_per_hour"]))
    except (KeyError, TypeError, ValueError):
        return 0


def formats() -> Tuple[str, ...]:
    raw = [x.strip().lower() for x in _env("IMAGE_GEN_FORMATS", "png,jpeg,webp").split(",")]
    got = tuple(dict.fromkeys("jpeg" if x == "jpg" else x for x in raw if x in _FORMATS))
    return got or ("png", "jpeg", "webp")


def url_hosts() -> List[str]:
    return [h.strip().lower().lstrip(".") for h in _env("IMAGE_GEN_URL_HOSTS").split(",") if h.strip()]


def _csv(key: str) -> List[str]:
    return list(dict.fromkeys(x.strip() for x in _setting(key).split(",") if x.strip()))


def is_paid(alias: str = "") -> bool:
    """Is `alias` (default: the model of the call) billed? A model of `paid_models`, an alias
    named in `IMAGE_MODELS_PAID`, or the configured `IMAGE_MODEL` with `IMAGE_GEN_PAID=1`."""
    m = alias or model()
    if m in _csv("image_models_paid"):
        return True
    if m == default_model() and _env("IMAGE_GEN_PAID").lower() in _TRUE:
        return True
    try:
        from .. import paid_models
        return paid_models.is_paid(m)
    except Exception:  # noqa: BLE001 - an unreadable registry means "not registered as paid"
        return False


def allowed_models() -> List[Dict[str, Any]]:
    """The image models a person may choose: `IMAGE_MODEL` (the default) then the aliases of
    `IMAGE_MODELS` (CSV). Nothing else is ever accepted. `paid` drives the «a pagamento» label and
    the confirmation step; no key, URL or price is in a row."""
    ids = list(dict.fromkeys([m for m in [default_model(), *_csv("image_models")] if m]))
    return [{"id": m, "label": m, "paid": is_paid(m), "default": m == default_model()} for m in ids]


def resolve_model(requested: str = "") -> Tuple[str, str]:
    """(alias, error): empty request = the default; anything not in `allowed_models()` is refused."""
    want = (requested or "").strip()
    if not want:
        return default_model(), ""
    if want not in {m["id"] for m in allowed_models()}:
        return "", "That image model is not available: choose one of the models the app offers."
    return want, ""


def users() -> Tuple[str, ...]:
    return authz.owners("IMAGE_GEN_USERS")


def allowed_for(principal: Any) -> bool:
    """Only the people named in `IMAGE_GEN_USERS` (default: the owner). A service token never."""
    return authz.is_owner(principal, "IMAGE_GEN_USERS")


# ── state: hourly counter, last use, drafts, one generation at a time ───────

_calls: Dict[str, List[float]] = {}
_gate: Optional[asyncio.Semaphore] = None
_gate_loop: Any = None


def reset() -> None:
    global _gate, _gate_loop
    _calls.clear()
    DRAFTS.clear()
    _gate = None
    _gate_loop = None


def _semaphore() -> asyncio.Semaphore:
    global _gate, _gate_loop
    loop = asyncio.get_running_loop()
    if _gate is None or _gate_loop is not loop:
        _gate, _gate_loop = asyncio.Semaphore(1), loop
    return _gate


def _spend(user: str, n: int) -> Optional[int]:
    """Count `n` images against the person's hour; None = ok, else the minutes to wait."""
    cap = max_per_hour()
    if cap <= 0:
        return None                     # no limit
    now = time.time()
    rows = [t for t in _calls.get(user, []) if t > now - 3600]
    if len(rows) + n > cap:
        _calls[user] = rows
        return max(1, int((rows[0] + 3600 - now) / 60) + 1) if rows else 1
    rows.extend([now] * n)
    _calls[user] = rows
    return None


def _last_path() -> str:
    return os.path.join(_env("DATA_DIR", "/data"), "image_gen_last.json")


def _note_use(model_name: str, ok: bool) -> None:
    try:
        with open(_last_path(), "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "model": model_name, "ok": bool(ok)}, f)
    except OSError:
        pass       # the dashboard line just shows no last use


def last_use() -> Optional[Dict[str, Any]]:
    try:
        with open(_last_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("ts"), (int, float)) else None
    except (OSError, ValueError):
        return None


def _audit(uid: str, size: str, n: int, prompt_chars: int, outcome: str, ms: int = 0, nbytes: int = 0) -> None:
    """The audit line: who, which model, how big, how long the prompt was, how it ended. Never the prompt."""
    log.info("image_gen user=%s model=%s size=%s n=%d prompt_chars=%d outcome=%s bytes=%d ms=%d",
             uid, model(), size or "auto", n, prompt_chars, outcome, nbytes, ms)


# ── the backend ─────────────────────────────────────────────────────────────

class GenError(Exception):
    """A message for the model (and, through it, the person); `code` goes to the audit."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _sniff(raw: bytes) -> Optional[str]:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return None


def host_allowed(url: str) -> bool:
    """A `url` answer is fetched only from the backend's own host or a listed host
    (`IMAGE_GEN_URL_HOSTS`), over http(s)."""
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or u.username or u.password:
        return False
    own = (urlparse(base_url()).hostname or "").lower()
    return host == own or any(host == h or host.endswith("." + h) for h in url_hosts())


async def _read_capped(resp: httpx.Response, limit: int) -> bytes:
    buf = bytearray()
    async for chunk in resp.aiter_bytes():
        buf.extend(chunk)
        if len(buf) > limit:
            raise GenError("too_large", f"The image backend sent more than {limit // 1024 // 1024} MB; "
                                        "it was dropped. Try a smaller size.")
    return bytes(buf)


def _provider_message(raw: bytes) -> str:
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
        err = d.get("error") if isinstance(d, dict) else None
        msg = err.get("message") if isinstance(err, dict) else err or (d.get("detail") if isinstance(d, dict) else "")
    except ValueError:
        msg = ""
    return " ".join(str(msg or "").split())[:200]


def _status_error(status: int, raw: bytes) -> GenError:
    why = _provider_message(raw)
    if status in (401, 403):
        return GenError("auth", "The image backend refused the credentials (HTTP %d): tell the administrator." % status)
    if status == 404:
        return GenError("not_found", f"The image model «{model()}» or its images endpoint was not found "
                                     "(HTTP 404): tell the administrator.")
    if status == 429:
        return GenError("backend_rate", "The image backend is rate-limiting: try again in a few minutes.")
    if status in (400, 422):
        return GenError("refused", "The image provider refused this request"
                                   + (f": {why}" if why else "") + ". Rephrase the prompt or change the size.")
    return GenError("backend_error", f"The image backend failed (HTTP {status})" + (f": {why}" if why else "") + ".")


async def _post(body: Dict[str, Any], limit: int,
                edit_images: Optional[List[Tuple[bytes, str]]] = None) -> Tuple[int, bytes]:
    """One call to the Images API: JSON to `/images/generations`, or, with `edit_images`, multipart
    `image[]` files plus the same fields as form values to `/images/edits`."""
    headers: Dict[str, str] = {} if edit_images else {"Content-Type": "application/json"}
    if _api_key():
        headers["Authorization"] = f"Bearer {_api_key()}"
    t = float(timeout_s())
    kw: Dict[str, Any]
    if edit_images:
        kw = {"data": {k: str(v) for k, v in body.items()},
              "files": [("image[]", (f"image{i}.{_EXT.get(mime, 'png')}", raw, mime))
                        for i, (raw, mime) in enumerate(edit_images, 1)]}
        path = "/images/edits"
    else:
        kw, path = {"json": body}, "/images/generations"
    try:
        async with http.client().stream("POST", base_url() + path, headers=headers, **kw,
                                        timeout=httpx.Timeout(t, connect=5.0)) as r:
            if r.status_code >= 400:
                return r.status_code, await _read_capped(r, 64 * 1024)
            return r.status_code, await _read_capped(r, limit)
    except httpx.TimeoutException:
        raise GenError("timeout", f"The image backend did not answer within {timeout_s()} s. The first picture "
                                  "can take minutes while the model loads (it may swap out the everyday model): "
                                  "tell the person to try again in a minute or two.")
    except httpx.TransportError:
        raise GenError("unreachable", "The image backend is not reachable right now: tell the administrator.")


async def _download(url: str, limit: int) -> bytes:
    if not host_allowed(url):
        raise GenError("url_host", "The backend answered with a link to a host that is not allowed "
                                   "(set IMAGE_GEN_URL_HOSTS): the image was not fetched.")
    headers = {}
    if _api_key() and (urlparse(url).hostname or "").lower() == (urlparse(base_url()).hostname or "").lower():
        headers["Authorization"] = f"Bearer {_api_key()}"
    try:
        async with http.client().stream("GET", url, headers=headers,
                                        timeout=httpx.Timeout(60.0, connect=5.0)) as r:
            if r.status_code != 200:                  # a redirect is a refusal too: follow_redirects is off
                raise GenError("download", f"The image link answered HTTP {r.status_code}.")
            return await _read_capped(r, limit)
    except httpx.TransportError:
        raise GenError("download", "The generated image could not be downloaded from the backend's link.")


async def request_images(prompt: str, size: str, n: int, seed: Optional[int],
                         edit_images: Optional[List[Tuple[bytes, str]]] = None
                         ) -> Tuple[List[Tuple[bytes, str]], Dict[str, Any], bool]:
    """([(bytes, format)], usage, seed_used). Raises GenError. With `edit_images` the call edits
    those pictures (`size` empty = keep their shape)."""
    limit = max_bytes()
    body: Dict[str, Any] = {"model": model(), "prompt": prompt, "n": n}
    if size:
        body["size"] = size
    fmt = _env("IMAGE_GEN_RESPONSE_FORMAT", "b64_json").lower()
    if fmt in ("b64_json", "url"):
        body["response_format"] = fmt
    if seed is not None:
        body["seed"] = seed
    raw_cap = (limit * 4 // 3 + 4096) * n + 65536
    status, raw = await _post(body, raw_cap, edit_images)
    seed_used = seed is not None
    if seed is not None and status in (400, 422):          # a backend that does not know `seed`
        body.pop("seed")
        seed_used = False
        status, raw = await _post(body, raw_cap, edit_images)
    if status >= 400:
        raise _status_error(status, raw)
    try:
        doc = json.loads(raw)
        rows = doc["data"] if isinstance(doc, dict) else None
    except (ValueError, KeyError):
        rows = None
    if not isinstance(rows, list) or not rows:
        raise GenError("bad_response", "The image backend answered without an image.")
    out: List[Tuple[bytes, str]] = []
    for row in rows[:MAX_N]:
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("b64_json"), str) and row["b64_json"]:
            if len(row["b64_json"]) > limit * 4 // 3 + 8:
                raise GenError("too_large", f"The image is larger than {limit // 1024 // 1024} MB; it was dropped.")
            try:
                data = base64.b64decode(row["b64_json"], validate=False)
            except ValueError:
                raise GenError("bad_response", "The image backend sent an unreadable image.")
        elif isinstance(row.get("url"), str) and row["url"]:
            data = await _download(row["url"], limit)
        else:
            continue
        if len(data) > limit:
            raise GenError("too_large", f"The image is larger than {limit // 1024 // 1024} MB; it was dropped.")
        kind = _sniff(data)
        if kind is None or kind not in formats():
            raise GenError("format", "The backend sent an image in a format that is not allowed "
                                     f"(allowed: {', '.join(formats())}).")
        out.append((data, kind))
    if not out:
        raise GenError("bad_response", "The image backend answered without an image.")
    usage = doc.get("usage") if isinstance(doc.get("usage"), dict) else {}
    return out, usage, seed_used


# ── result → artifact ───────────────────────────────────────────────────────

def page(data: bytes, kind: str, prompt: str, label: str) -> str:
    """The artifact: the picture and a caption saying it is AI-generated, with the prompt."""
    cap = " ".join(prompt.split())
    cap = cap if len(cap) <= CAPTION_CHARS else cap[:CAPTION_CHARS - 1] + "…"
    b64 = base64.b64encode(data).decode()
    return ("<!doctype html><meta charset=utf-8><meta name=\"generator\" content=\"AI-generated image\">"
            "<style>body{margin:0;font:14px system-ui,sans-serif;background:#fff;color:#222}"
            "figure{margin:0}img{display:block;max-width:100%;height:auto;margin:0 auto}"
            "figcaption{padding:8px 12px;font-size:12px;color:#555}"
            "b{background:#eee;border-radius:4px;padding:1px 6px;margin-right:6px}</style>"
            f"<figure><img alt=\"{html.escape(label, quote=True)}\" src=\"data:{_FORMATS[kind]};base64,{b64}\">"
            f"<figcaption><b>AI-generated</b>{html.escape(cap)}</figcaption></figure>")


async def _save(ctx: ToolContext, images: List[Tuple[bytes, str]], prompt: str) -> List[str]:
    from ..artifacts import spec
    from ..artifacts import tool as art_tool
    from ..artifacts.store import store
    from .. import spaces
    conv = ctx.conversation or {}
    st, lim = store(), spec.limits()
    snippet = " ".join(prompt.split())[:60]
    lines: List[str] = []
    for i, (data, kind) in enumerate(images, 1):
        label = f"AI-generated image: {snippet}"
        content = page(data, kind, prompt, label)
        title = spec.clean_title(TITLE_PREFIX + snippet + (f" ({i}/{len(images)})" if len(images) > 1 else ""))
        if len(content.encode()) > lim["max_file_bytes"]:
            lines.append(f"- image {i}: too large to show in the chat")
            continue
        if st.count_conversation(conv["id"]) >= lim["max_per_conversation"]:
            lines.append(f"- image {i}: not shown (this conversation has too many artifacts)")
            continue
        art = st.create(conv["id"], conv["owner"], "html", title, content, turn_id=ctx.turn_id,
                        space_id=spaces.space_id(ctx.principal))
        await art_tool._emit(ctx, art_tool.ref(art))
        lines.append(f"- image {i} ({kind}, {len(data) // 1024} KB) → artifact {art['id']}")
    return lines


# ── the confirmation draft of a paid alias ──────────────────────────────────

@dataclass
class Draft:
    id: str
    user_id: str
    token_name: str
    session_id: Any
    turn_id: str
    params: Dict[str, Any]
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def _take_draft(ctx: ToolContext, cid: str) -> Tuple[Optional[Draft], str]:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)
    d, p = DRAFTS.get(cid), ctx.principal
    if (d is None or d.user_id != p.user_id or d.token_name != p.token_name
            or d.session_id != getattr(ctx.session, "id", None)):
        return None, "Unknown or expired request (10 minutes): prepare a new one."
    if d.turn_id == ctx.turn_id:
        return None, ("Not generated: the confirmation must come from the user in their NEXT message. "
                      "Tell them what will be generated and ask whether to proceed.")
    if not mail_rules.is_confirmation(ctx.user_text):
        return None, ("Not generated: the user's message is not an explicit confirmation (yes). "
                      "If they want changes, call the tool again; otherwise ask again.")
    DRAFTS.pop(cid, None)
    return d, ""


# ── the tool ────────────────────────────────────────────────────────────────

def _clean(args: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    prompt = " ".join(str(args.get("prompt") or "").split())
    if not prompt:
        return None, "Nothing to draw: pass what the picture should show in 'prompt'."
    if len(prompt) > MAX_PROMPT_CHARS:
        return None, f"The prompt is too long ({len(prompt)} characters, at most {MAX_PROMPT_CHARS}): shorten it."
    source = str(args.get("source_image") or "").strip()
    if source and source != ATTACHED and not _ART_ID.fullmatch(source):
        return None, ("source_image must be 'attached' (the photo the person sent with this message) or the "
                      "artifact id of a picture made earlier in this conversation.")
    size = str(args.get("size") or ("" if source else SIZES[0])).strip().lower()
    if size and size not in SIZES:
        return None, f"Size '{size}' is not available: choose one of {', '.join(SIZES)}."
    try:
        n = int(args.get("n") or 1)
    except (TypeError, ValueError):
        n = 1
    n = max(1, min(MAX_N, n))
    seed: Optional[int] = None
    if args.get("seed") not in (None, ""):
        try:
            seed = int(args["seed"])
        except (TypeError, ValueError):
            return None, "The seed must be a whole number."
        if not 0 <= seed < 2 ** 32:
            return None, "The seed must be between 0 and 4294967295."
    return {"prompt": prompt, "size": size, "n": n, "seed": seed, "source": source}, ""


def _source_images(ctx: ToolContext, source: str) -> Tuple[Optional[List[Tuple[bytes, str]]], str]:
    """The picture to edit: ([(bytes, mime)], "") or (None, why). `attached` is the photo the person
    sent with THIS message; an artifact id must be a picture of this very conversation."""
    limit = max_bytes()
    if source == ATTACHED:
        img = getattr(ctx, "user_image", None)
        if img is None:
            return None, ("There is no photo attached to this message: ask the person to attach the picture "
                          "to edit, then call the tool again.")
        try:
            raw = base64.b64decode(img.b64, validate=False)
        except ValueError:
            return None, "The attached photo could not be read."
        mime = _sniff(raw) or ""
        mime = _FORMATS.get(mime, "")
        if not mime or len(raw) > limit:
            return None, "The attached photo is in a format that cannot be edited (png, jpeg or webp)."
        return [(raw, mime)], ""
    from ..artifacts.store import store
    conv = ctx.conversation or {}
    art = store().get(source)
    if not art or art.get("conversation_id") != conv.get("id") or art.get("owner") != conv.get("owner"):
        return None, "That picture was not found in this conversation."
    ver = store().version(source) or {}                  # the latest version holds the content
    m = _DATA_URI.search(str(ver.get("content") or ""))
    if not m:
        return None, "That artifact is not a picture that can be edited."
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except ValueError:
        return None, "That picture could not be read."
    if len(raw) > limit:
        return None, "That picture is too large to edit."
    return [(raw, m.group(1))], ""


async def _run(ctx: ToolContext, params: Dict[str, Any]) -> str:
    from .. import paid_models, spaces
    from ..errors import ApiError
    uid = ctx.principal.user_id
    prompt, size, n, seed = params["prompt"], params["size"], params["n"], params["seed"]
    source = params.get("source") or ""
    edit: Optional[List[Tuple[bytes, str]]] = None
    if source:
        edit, why = params.get("_edit"), ""         # a confirmed draft kept the picture (the photo is gone by then)
        if edit is None:
            edit, why = _source_images(ctx, source)
        if edit is None:
            _audit(uid, size or "auto", n, len(prompt), "no_source")
            return "Not generated: " + why
    paid = is_paid()
    person = spaces.person(ctx.principal)
    if paid:
        try:
            paid_models.ensure_budget(model(), person)
        except ApiError as e:
            _audit(uid, size, n, len(prompt), "budget")
            report(source="image_gen", err="budget")
            return f"Not generated: {e.message}."
    wait = _spend(uid, n)
    if wait is not None:
        _audit(uid, size, n, len(prompt), "rate_limit")
        report(source="image_gen", err="rate_limit")
        return (f"Not generated: the hourly limit of {max_per_hour()} images is used up. "
                f"Tell the person to try again in about {wait} minutes.")
    t0 = time.monotonic()
    async with _semaphore():
        try:
            images, usage, seed_used = await request_images(prompt, size, n, seed, edit)
        except GenError as e:
            ms = int((time.monotonic() - t0) * 1000)
            _audit(uid, size, n, len(prompt), e.code, ms)
            _note_use(model(), False)
            report(source="image_gen", err=e.code)
            return "Not generated: " + e.message
    ms = int((time.monotonic() - t0) * 1000)
    nbytes = sum(len(d) for d, _ in images)
    if paid:
        try:
            paid_models.record(person, model(), "image_gen", uuid.uuid4().hex[:12],
                               int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
                               int(usage.get("output_tokens") or usage.get("completion_tokens") or 0))
        except Exception:  # noqa: BLE001 - the picture exists: never lose it over the ledger
            log.exception("image_gen: paid usage not recorded")
    lines = await _save(ctx, images, prompt)
    _audit(uid, size, n, len(prompt), "ok", ms, nbytes)
    _note_use(model(), True)
    report(source="image_gen", results=len(images), detail=f"{ms / 1000:.0f} s")
    note = "" if seed is None or seed_used else " The backend ignored the seed."
    return ("Generated " + (f"{len(images)} images" if len(images) > 1 else "1 image")
            + f" ({'edited from ' + ('the attached photo' if source == ATTACHED else 'an earlier picture') if source else size}, AI-generated, shown to the user in the chat as an artifact):\n" + "\n".join(lines)
            + "\nAnswer in one short sentence; do not describe the picture as if you had seen it, and do not "
              "repeat the prompt." + note)


async def _generate(ctx: ToolContext, args: Dict[str, Any]) -> str:
    uid = ctx.principal.user_id
    if not available():
        _audit(uid, "-", 0, 0, "not_configured")
        return "Image generation is not configured on this server: tell the person to ask the administrator."
    if not allowed_for(ctx.principal):
        _audit(uid, "-", 0, 0, "not_allowed")
        return "Image generation is not enabled for this person: the administrator can enable it."
    conv = ctx.conversation or {}
    if not conv.get("id") or not conv.get("owner"):
        return ("Not generated: pictures are shown in a saved chat conversation (the app or the web chat); "
                "this one cannot show them.")
    if getattr(ctx, "image_mode", False):
        # the composer's image mode: ONE call per turn, the server's own; the model never makes a second
        if ctx.image_called:
            return ("Not generated: this turn already asked for its picture (image mode). "
                    "Do not call generate_image again.")
        ctx.image_called = True
    cid = str(args.get("confirm_id") or "").strip()
    if cid:
        d, why = _take_draft(ctx, cid)
        if d is None:
            return why
        if d.params.get("source"):
            alias, err = (edit_model(), "") if edit_available() else ("", "Image editing is not configured.")
        else:
            alias, err = resolve_model(str(d.params.get("model") or ""))    # the list may have changed meanwhile
        if not alias:
            return "Not generated: " + err
        with using(alias):
            return await _run(ctx, d.params)
    # In the composer's image mode a photo sent with the message is the thing to edit or replicate.
    if (getattr(ctx, "image_mode", False) and getattr(ctx, "user_image", None) is not None
            and edit_available() and not str(args.get("source_image") or "").strip()):
        args = {**args, "source_image": ATTACHED}
    params, err = _clean(args)
    if params is None:
        return err
    if params["source"]:
        # The editing model is the administrator's (`IMAGE_EDIT_MODEL`), never one the language model names.
        if not edit_available():
            _audit(uid, "-", 0, 0, "edit_not_configured")
            return ("Image editing is not configured on this server: tell the person to ask the "
                    "administrator (IMAGE_EDIT_MODEL).")
        alias, err = edit_model(), ""
    else:
        # The model of the picture comes from the composer's image mode (ctx.image_model, set by the
        # server from the request), never from the arguments the language model wrote.
        alias, err = resolve_model(str(getattr(ctx, "image_model", "") or ""))
    if not alias:
        _audit(uid, "-", 0, 0, "model_not_allowed")
        return "Not generated: " + err
    params["model"] = alias
    with using(alias):
        if is_paid():
            if params["source"]:                     # the attached photo only exists in THIS turn: keep it in the draft
                params["_edit"], why = _source_images(ctx, params["source"])
                if params["_edit"] is None:
                    return "Not generated: " + why
            d = Draft(id=uuid.uuid4().hex[:8], user_id=uid, token_name=ctx.principal.token_name,
                      session_id=getattr(ctx.session, "id", None), turn_id=ctx.turn_id, params=params)
            DRAFTS[d.id] = d
            n = params["n"]
            what = "Modifico la foto" if params["source"] else f"Genero {n} immagin{'i' if n > 1 else 'e'} ({params['size']})"
            text = (f"{what} con il modello a pagamento «{model()}»: costa credito"
                    + (" e la foto viene inviata a quel servizio" if params["source"] else "") + ". Procedo?")
            ctx.confirm = {"id": d.id, "tool": NAME, "text": text}
            report(results=0, source="image_gen:draft")
            return (f"NOT DONE YET — this model is paid and needs the user's confirmation.\n{text}\n"
                    "Ask the user whether to proceed. Only if their NEXT message is a yes, call generate_image with "
                    f"confirm_id=\"{d.id}\" (valid 10 minutes). If they want to change something, call the tool "
                    "again with the new parameters.")
        return await _run(ctx, params)


# ── what the apps ask: is the composer's image mode offered, and with which models ──

router = APIRouter(prefix="/v1/app")


def offer(p: Any) -> Dict[str, Any]:
    """The composer's «Generate image» entry for `p`: shown only when the function is on, the person
    is enabled and the space allows it. No key, URL or price."""
    from .. import spaces
    on = available() and allowed_for(p) and spaces.tool_allowed(p, NAME)
    return {"enabled": bool(on), "default": default_model() if on else "",
            "models": allowed_models() if on else []}


@router.get("/image-models")
async def image_models(p: Principal = Depends(require_principal)):
    return offer(p)


register(ServerTool(
    NAME,
    "Generate a picture from a text description and show it to the user in the chat (an AI-generated "
    "image, labelled as such). Use it only when the user asks for a picture, drawing, illustration or "
    "photo-like image. Write 'prompt' as a concrete visual description (subject, setting, style, light, "
    "composition); it is sent to the image model as written, so add nothing personal the user did not say. "
    "A picture can take from half a minute to a few minutes. To EDIT or REPLICATE a photo, set 'source_image': "
    "'attached' for the photo the user sent with this message, or the artifact id of a picture made earlier in "
    "this conversation; then 'prompt' says what to change or keep (\"make the car red, keep everything else\"); "
    "'size' is optional and the original shape is kept by default. Any photo may be edited at the user's request.",
    {"type": "object", "properties": {
        "prompt": {"type": "string", "description": "what the picture shows (the model's own wording, visual, concrete)"},
        "size": {"type": "string", "enum": list(SIZES),
                 "description": "1024x1024 square (default), 1344x768 landscape, 768x1344 portrait"},
        "n": {"type": "integer", "minimum": 1, "maximum": MAX_N, "description": "how many variants (1-2, default 1)"},
        "seed": {"type": "integer", "description": "optional: a fixed seed to repeat or vary a result"},
        "source_image": {"type": "string",
                         "description": "to edit/replicate: 'attached' (the photo sent with this message) or the artifact id of an earlier picture"},
        "confirm_id": {"type": "string", "description": "only after the user said yes to a paid-model request"}},
     "required": ["prompt"]},
    _generate, source="image_gen", timeout_s=960, feature="image_gen",
    allow=allowed_for,
    ability="drawing pictures on request",
    hint="Generate a picture only when the user asks for one; never as an illustration nobody asked for. After "
         "it is generated, answer in one short sentence.",
    idempotency="key", idem_fields=("prompt", "size", "n", "seed", "source_image", "confirm_id"),
    idem_when=lambda a: (not is_paid()) or bool((a or {}).get("confirm_id")),
    idem_ok=lambda out: str(out).startswith("Generated")))

__all__ = ["NAME", "SIZES", "available", "last_use", "reset", "router", "offer"]
