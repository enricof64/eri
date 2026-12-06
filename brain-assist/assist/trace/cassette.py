# SPDX-License-Identifier: AGPL-3.0-only
"""Cassettes: record a run of the agent loop once, replay it with no model (SPEC §843.4).

A cassette is a JSONL file: a header line, then one line per model call (`llm`) and per tool call
(`tool`), in the order they happened. `Player` answers the loop's model calls from the file and the
tools through the eval fixtures, so a test of the LOOP (routing, guards, approvals, fallbacks, the
tool sequence) runs in milliseconds, offline, deterministically. It tests the loop, not the model.

    {"cassette": 1, "id": "read-url-summary", "synthetic": true, "question": "...", "expect": {...}}
    {"kind": "llm", "call": "chat_stream", "fp": "ab12..", "summary": "...", "res": {...}}
    {"kind": "tool", "name": "read_url", "args": {...}, "ok": true, "text": "..."}

PRIVACY (this is the rule of the module, not a detail):
- Cassettes are for eval and development ONLY. Nothing in the server records one: a `Recorder` is
  created by a developer script or a test, and it captures only the eval turn it runs itself
  (`Recorder.run`, scoped by a context variable: another turn in the same process is never seen).
- `Recorder(synthetic=True)` is mandatory: the caller attests the conversation is invented.
- Whatever is written goes through `scrub` (emails, phone numbers, addresses, IPs, tokens, long
  numbers, coordinates, URL queries are replaced) and the result of a private-read tool is replaced
  by a placeholder. `lint` re-checks a file; a CI test lints every committed cassette.

MATCHING: a model call is matched by KIND and a lenient fingerprint of the conversation shape (the
roles in order plus the name and arguments of every tool call the model made), NOT by the prompt or
the tool results: a prompt edit does not break a cassette, a loop that now calls another tool or in
another order does, with a readable diff (`CassetteMismatch`).
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import re
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

VERSION = 1
PRIVATE_PLACEHOLDER = "[private tool result omitted from the cassette]"
SAFE_HOSTS = ("example.com", "example.org", "example.net", "example.test", "localhost")


class CassetteError(AssertionError):
    pass


class CassetteMismatch(CassetteError):
    """The loop did something the cassette does not say it did. The message shows both sides."""


# ── redaction ───────────────────────────────────────────────────────────────────────────────────────
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_PHONE_INTL = re.compile(r"(?<!\w)\+\d[\d ().-]{7,}\d")
_PHONE_NAT = re.compile(r"(?<![\d-])0\d(?:[ .-]?\d{2}){4}(?!\d)")
_LONG_NUM = re.compile(r"(?<![\w.])\d{9,}(?![\w])")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[ ]?(?:[A-Z0-9]{4}[ ]?){3,7}[A-Z0-9]{1,4}\b")
_TOKEN = re.compile(r"\b(?:eyJ[\w-]{10,}\.[\w-]+\.[\w-]+|[A-Za-z0-9_-]{32,}|(?:sk|pk|ghp|gho|xox[bap])[-_][A-Za-z0-9_-]{16,})\b")
_GEO = re.compile(r"(?<![\d.])-?\d{1,3}\.\d{4,}\s*[,;]\s*-?\d{1,3}\.\d{4,}(?![\d.])")


def _url(m: "re.Match[str]") -> str:
    u = m.group(0)
    host = re.sub(r"^https?://", "", u, flags=re.I).split("/")[0].split("@")[-1].split(":")[0].lower()
    if not any(host == h or host.endswith("." + h) for h in SAFE_HOSTS):
        return "<url>"
    return re.split(r"[?#]", u, 1)[0]            # an example URL keeps its path, never a query or fragment


def scrub(text: str) -> str:
    """The text with everything that looks personal replaced by a marker. Idempotent."""
    t = _URL.sub(_url, text)
    t = _EMAIL.sub("<email>", t)
    t = _IBAN.sub("<iban>", t)
    t = _GEO.sub("<geo>", t)
    t = _PHONE_INTL.sub("<phone>", t)
    t = _PHONE_NAT.sub("<phone>", t)
    t = _IPV4.sub("<ip>", t)
    t = _TOKEN.sub("<token>", t)
    return _LONG_NUM.sub("<number>", t)


def scrub_json(o: Any) -> Any:
    if isinstance(o, str):
        return scrub(o)
    if isinstance(o, list):
        return [scrub_json(x) for x in o]
    if isinstance(o, dict):
        return {scrub(str(k)): scrub_json(v) for k, v in o.items()}
    return o


def lint(path: Any) -> List[str]:
    """Problems that must keep a cassette out of the repository (empty = fine)."""
    out: List[str] = []
    try:
        c = Cassette.load(path)
    except (OSError, ValueError, CassetteError) as e:
        return [f"unreadable: {e}"]
    if c.header.get("synthetic") is not True:
        out.append("header.synthetic is not true")
    blob = json.dumps([c.header, *c.entries], ensure_ascii=False)
    for s in re.findall(r'"((?:[^"\\]|\\.)*)"', blob):
        s = s.encode().decode("unicode_escape", "ignore") if "\\" in s else s
        if scrub(s) != s:
            out.append(f"personal-looking text: {s[:60]!r}")
            break
    return out


# ── fingerprint ─────────────────────────────────────────────────────────────────────────────────────
def _text(c: Any) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(str(p.get("text") or "") for p in c if isinstance(p, dict))
    return ""


def _canon(args: Any) -> str:
    try:
        a = json.loads(args) if isinstance(args, str) else args
    except ValueError:
        a = str(args)
    return json.dumps(scrub_json(a), sort_keys=True, ensure_ascii=False, default=str)


def fingerprint(messages: List[dict]) -> tuple:
    """`(fp, summary)`: the shape of the conversation as the model sees it, without the prompt text."""
    shape: List[str] = []
    for m in messages or []:
        role = m.get("role")
        if role == "system":
            continue
        shape.append(role or "?")
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            shape.append(f"call:{fn.get('name')}:{_canon(fn.get('arguments'))}")
    calls = [x.split(":")[1] for x in shape if x.startswith("call:")]
    return hashlib.sha1("\n".join(shape).encode()).hexdigest()[:16], f"{len(shape)} items, roles/calls={shape_roles(shape)}, tool calls={calls}"


def shape_roles(shape: List[str]) -> str:
    return ",".join(x if not x.startswith("call:") else "call" for x in shape)


def _unwrap(text: str) -> str:
    """The dispatcher wraps external content as data; the eval fixture wraps it again: give it the inner text."""
    from .. import untrusted
    m = re.match(rf"^<{untrusted.TAG}[^>]*>\n(.*)\n</{untrusted.TAG}>$", text or "", re.S)
    return m.group(1) if m else text


# ── the file ────────────────────────────────────────────────────────────────────────────────────────
class Cassette:
    def __init__(self, header: Dict[str, Any], entries: List[Dict[str, Any]]):
        self.header, self.entries = header, entries

    @property
    def id(self) -> str:
        return str(self.header.get("id") or "")

    @classmethod
    def load(cls, path: Any) -> "Cassette":
        rows = [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not rows or rows[0].get("cassette") != VERSION:
            raise CassetteError(f"{path}: not a v{VERSION} cassette (first line must be the header)")
        for r in rows[1:]:
            if r.get("kind") not in ("llm", "tool"):
                raise CassetteError(f"{path}: unknown entry kind {r.get('kind')!r}")
        return cls(rows[0], rows[1:])

    def dump(self, path: Any) -> None:
        lines = [json.dumps(scrub_json(r), ensure_ascii=False, sort_keys=False) for r in [self.header, *self.entries]]
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def tools(self) -> List[Dict[str, Any]]:
        return [e for e in self.entries if e["kind"] == "tool"]

    def llm(self) -> List[Dict[str, Any]]:
        return [e for e in self.entries if e["kind"] == "llm"]

    def fixtures(self) -> Dict[str, Any]:
        """The eval fixtures that make the real dispatcher answer what the run got: one item per call, per tool."""
        fx: Dict[str, Any] = dict(self.header.get("fixtures") or {})
        per: Dict[str, List[Any]] = {}
        for t in self.tools():
            per.setdefault(t["name"], []).append({"text": _unwrap(t.get("text", ""))} if t.get("ok", True)
                                                 else {"error": str(t.get("err") or "error")})
        fx.update(per)
        return fx

    def as_case(self) -> Dict[str, Any]:
        """An eval case (assist/eval/cases.py) for this run: scored by `cases.score` like any other."""
        h = self.header
        case: Dict[str, Any] = {"id": self.id, "category": h.get("category") or "cassette",
                                "question": h["question"], "fixtures": self.fixtures()}
        for k in ("setup", "expect", "allow_tools", "strict_tools", "turns", "client"):
            if k in h:
                case[k] = h[k]
        return case


# ── recording (eval/dev only) ────────────────────────────────────────────────────────────────────────
RECORDING: contextvars.ContextVar[Optional["Recorder"]] = contextvars.ContextVar("cassette_rec", default=None)


class Recorder:
    """Records the eval turn it runs, nothing else (a context variable scopes it to this task tree)."""

    def __init__(self, path: Any, *, id: str, question: str, synthetic: bool, **header: Any):  # noqa: A002
        if synthetic is not True:
            raise ValueError("a cassette records an INVENTED conversation only: pass synthetic=True to attest it")
        self.path = path
        self.header = {"cassette": VERSION, "id": id, "synthetic": True, "question": question, **header}
        self.entries: List[Dict[str, Any]] = []

    # the hooks and the llm wrappers call these; they act only inside `run`
    def _tool(self, ctx: Any, name: str, args: Any, res: Any) -> None:
        from ..eval import policy as eval_policy
        if RECORDING.get() is not self or not eval_policy.active(getattr(ctx, "channel", None)):
            return
        from .. import egress
        _cid, _n, out, ok, _ms, entry = res
        text = PRIVATE_PLACEHOLDER if egress.is_private_read(name) else str(out)
        e: Dict[str, Any] = {"kind": "tool", "name": name, "args": scrub_json(args), "ok": bool(ok), "text": scrub(text)}
        if not ok:
            e["err"] = str((entry or {}).get("err") or "error")
        self.entries.append(e)

    def _llm(self, call: str, messages: List[dict], res: Dict[str, Any]) -> None:
        if RECORDING.get() is not self:
            return
        fp, summary = fingerprint(messages)
        msg = dict(res.get("message") or {})
        for k in ("reasoning_content", "reasoning", "thinking_blocks"):
            msg.pop(k, None)
        self.entries.append({"kind": "llm", "call": call, "fp": fp, "summary": summary, "res": {
            "message": msg, "usage": res.get("usage") or {}, "finish_reason": res.get("finish_reason")}})

    async def run(self, p: Any, case: Dict[str, Any], **kw: Any) -> Dict[str, Any]:
        """Run `case` as one eval turn (assist/eval/runner.run_case) and write the cassette."""
        from .. import llm
        from ..eval import runner
        from ..orchestration import hooks
        orig_chat, orig_stream = llm.chat, llm.chat_stream
        rec = self

        async def chat(messages, *a, **k):
            res = await orig_chat(messages, *a, **k)
            rec._llm("chat", messages, res)
            return res

        async def chat_stream(messages, *a, **k):
            async for ev in orig_stream(messages, *a, **k):
                if "final" in ev:
                    rec._llm("chat_stream", messages, {"message": ev["final"], "usage": ev.get("usage"),
                                                       "finish_reason": ev.get("finish_reason")})
                yield ev

        llm.chat, llm.chat_stream = chat, chat_stream
        hooks.add_after(self._tool)
        tok = RECORDING.set(self)
        try:
            out = await runner.run_case(p, case, **kw)
        finally:
            RECORDING.reset(tok)
            hooks.remove(self._tool)
            llm.chat, llm.chat_stream = orig_chat, orig_stream
        Cassette(self.header, self.entries).dump(self.path)
        return out


# ── playing ─────────────────────────────────────────────────────────────────────────────────────────
class Player:
    """Answers the loop's model calls from a cassette. Use as a context manager around an eval turn."""

    def __init__(self, cassette: Cassette, *, allow_extra_llm: bool = False):
        self.cassette = cassette
        self.allow_extra_llm = allow_extra_llm
        self._left = list(cassette.llm())
        self.tool_calls: List[Dict[str, Any]] = []
        self.misses: List[str] = []
        self._orig: Dict[str, Any] = {}

    def _take(self, call: str, messages: List[dict]) -> Dict[str, Any]:
        fp, summary = fingerprint(messages)
        for i, e in enumerate(self._left):
            if e["call"] == call and e["fp"] == fp:
                return self._left.pop(i)["res"]
        want = self._left[0] if self._left else None
        msg = (f"cassette {self.cassette.id!r}: the loop made a model call the cassette does not have.\n"
               f"  got      : {call} {fp} ({summary})\n"
               f"  expected : {(want['call'] + ' ' + want['fp'] + ' (' + want['summary'] + ')') if want else 'no more model calls'}")
        self.misses.append(msg)
        if self.allow_extra_llm:
            return {"message": {"role": "assistant", "content": "ok"}, "usage": {}, "finish_reason": "stop"}
        raise CassetteMismatch(msg)

    def _observe(self, ctx: Any, name: str, args: Any, res: Any) -> None:
        self.tool_calls.append({"name": name, "args": scrub_json(args)})

    def __enter__(self) -> "Player":
        from .. import llm
        from ..orchestration import hooks
        self._orig = {"chat": llm.chat, "chat_stream": llm.chat_stream}
        me = self

        async def chat(messages, *a, **k):
            r = me._take("chat", messages)
            return {"message": dict(r["message"]), "ms": 1, "usage": r.get("usage") or {}, "timings": None,
                    "finish_reason": r.get("finish_reason")}

        async def chat_stream(messages, *a, **k) -> AsyncIterator[Dict[str, Any]]:
            r = me._take("chat_stream", messages)
            msg = dict(r["message"])
            text = msg.get("content") or ""
            for i in range(0, len(text), 40):
                yield {"delta": text[i:i + 40]}
            yield {"final": msg, "usage": r.get("usage") or {}, "first_token_ms": 1,
                   "finish_reason": r.get("finish_reason"), "ms": 1}

        llm.chat, llm.chat_stream = chat, chat_stream
        hooks.add_after(self._observe)
        return self

    def __exit__(self, *exc: Any) -> None:
        from .. import llm
        from ..orchestration import hooks
        llm.chat, llm.chat_stream = self._orig["chat"], self._orig["chat_stream"]
        hooks.remove(self._observe)

    def check_complete(self) -> None:
        """Everything the cassette says happened happened: every model call used, the same tools in the same order."""
        if self.misses:
            raise CassetteMismatch("\n".join(self.misses))
        problems: List[str] = []
        if self._left:
            problems.append("model calls recorded but not made: " + "; ".join(
                f"{e['call']} {e['fp']} ({e['summary']})" for e in self._left))
        want = [{"name": t["name"], "args": t.get("args")} for t in self.cassette.tools()]
        got = [{"name": t["name"], "args": t["args"]} for t in self.tool_calls]
        if want != got:
            problems.append(f"tool calls differ.\n  recorded: {json.dumps(want, ensure_ascii=False)}\n"
                            f"  made    : {json.dumps(got, ensure_ascii=False)}")
        if problems:
            raise CassetteMismatch(f"cassette {self.cassette.id!r}: " + "\n".join(problems))
