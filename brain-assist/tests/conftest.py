# SPDX-License-Identifier: MPL-2.0
"""Infrastruttura dei test: un backend finto (eri-brain-api, LiteLLM, HA, SearXNG)
servito da httpx.MockTransport, cosi' i test non toccano la rete."""
import glob
import json
import os
import sqlite3
import sys
from typing import Any, Callable, Dict, List, Optional

# SQLite without fsync in the tests. The stores open a connection and commit
# for almost every call; on the CI runner the temp dir sits on docker.img
# (btrfs on a loop device) where every commit waits for a superblock write,
# so the suite took 11-17 minutes there against about one minute on tmpfs and
# hit the job's 20-minute limit. Durability is not what these tests check.
_sqlite_connect = sqlite3.connect


def _connect_without_fsync(*args, **kwargs):
    conn = _sqlite_connect(*args, **kwargs)
    try:
        conn.execute("PRAGMA synchronous=OFF")
    except sqlite3.Error:
        pass
    return conn


sqlite3.connect = _connect_without_fsync

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# brain_core/instance.py (impostazioni d'istanza): nell'immagine sta in
# /app/brain_core, qui si prende dal repository.
sys.path.insert(1, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "packages"))

# The finance module mounts only behind FINANCE_VIEW_ENABLED or ERI_MODULES (assist/modules.py). The suite exercises the whole
# HTTP surface (route snapshot, finance routers, tools), so it declares finance; tests of the table itself pass their own env.
os.environ.setdefault("ERI_MODULES", "finance")
os.environ.setdefault("MAIL_AUTOREPLY_MX_HOSTS", "mx.example.net")     # the owner level needs our MX named (default is fail closed); tests of that default clear it
os.environ.setdefault("MAIL_AUTOREPLY_AUTHSERV_ID", "mx.example.net")  # without our authserv-id no pass is believed (fail closed); tests of that clear it
os.environ.setdefault("GMAIL_UNITS_PER_MIN", "0")     # the Gmail unit budget is off in tests; its own tests build one

# CI's Italian sanity step runs the whole process on `it`, import-time constants included
# (e.g. `assist.prompt.LANGUAGE`); every other run leaves the language unset = the product default, English.
if os.environ.get("ASSIST_TEST_LANG"):
    os.environ["ASSIST_LANG"] = os.environ["ASSIST_TEST_LANG"]
os.environ.update({
    "OUTBOUND_GUARD_MODE": "off", "DAV_DISCOVERY": "off", "ERI_BRAIN_API_URL": "http://mem0", "RAG_API_URL": "http://rag", "BRAIN_REST_TOKEN": "svc",
    "LITELLM_BASE": "http://llm/v1", "LITELLM_KEY": "k", "HA_URL": "http://ha",
    "HA_TOKEN": "hatok", "SEARXNG_URL": "http://searx",
    # a fixture alias for the BATCH role: the code never names a model, so neither do the tests
    "BATCH_MODEL": "role-batch-fixture",
    # vuote apposta: il container di sviluppo le imposta, e i test non devono
    # ereditarle (altrimenti la TTS andrebbe verso pocket-tts vero)
    "TTS_BASE": "", "TTS_MODEL": "eri-voce", "STT_BASE": "", "ASK_BUDGET_S": "2.5",
    # P9: nessun canale WhatsApp nei test, salvo quelli che lo configurano
    # esplicitamente (tests/test_channels.py)
    "CHANNELS_CONFIG": "/nonexistent/channels.json",
    # impostazioni d'istanza: niente giro verso eri-brain-api all'avvio dell'app
    "INSTANCE_SETTINGS_SYNC": "0",
    # i test sono scritti con orari di Parigi (il default neutro e UTC)
    "ASSIST_TZ": "Europe/Paris",
    # «ERI ha risposto» subito, senza l'attesa del client che si riconnette
    # (tests/test_turns_background.py la prova esplicitamente)
    "TURN_NOTIFY_GRACE_S": "0",
    # approval outcomes coalesce for 3 s in production (§26.7): a short wait here
    "AUTORESUME_DEBOUNCE_S": "0.05",
    # SPEC §111: no ledger/review LLM calls unless a test turns it on (tests/test_quality*.py)
    "QUALITY_LOOP": "0",
})
# Il proprietario dell'installazione non ha piu' un default cablato
# (assist/owner.py): i test fissano quello che i casi si aspettano. Lo stesso
# per l'host delle ops e la casa del meteo (nessun default nel codice).
os.environ.update({
    "BRAIN_DEFAULT_USER": "erin", "BRAIN_OWNER_NAME": "Erin",
    "OPS_SSH_TARGET": "root@192.0.2.10",
    # the whitelists of stato_server / azione_server come from the install (V2-M5, empty by default)
    "OPS_CONTAINERS": "llama-swap,litellm,eri-brain-api,eri-rag-api,eri-brain-ingest,paperless-ngx,immich_server,hermes",
    "OPS_LOG_KEYS": "syslog,restic,restic-drill,hermes-ops",
    "OPS_SCRIPT_KEYS": "backup-hetzner,backup-check,backup-drill,hermes-config-check,graph-update,second-brain-cron",
    "OPS_HEALTH_KEYS": "litellm,llama-swap,eri-brain-api,rag,healthchecks,hermes",
    "OPS_STOPPED_BY_DESIGN": "hermes",
    "OPS_RESTARTABLE": "llama-swap,litellm,eri-brain-api,eri-brain-ingest,eri-rag-api,paperless-ngx",
    "OPS_MODELS": "qwen38-27b,gemma-4-31b,qwen36-35b-a3b,qwen3.6-27b,gemma-26b-a4b,paddleocr-vl-1.6,"
                  "paddleocr-vl-1.5,unlimited-ocr,bge-m3,bge-m3-cpu",
    "WEATHER_HOME_NAME": "Springfield", "WEATHER_HOME_LAT": "48.90", "WEATHER_HOME_LON": "2.31",
})
# P9: archivi su disco in una cartella temporanea (mai /data), worker dei
# lavori in background spento (i test lo pilotano con process_next), posta e
# segreti delle rotte assenti salvo nei test che li impostano.
import tempfile as _tempfile  # noqa: E402
_P9_DIR = _tempfile.mkdtemp(prefix="brain-assist-test-")
os.environ.update({
    "BG_WORKER": "0", "BG_STORE": os.path.join(_P9_DIR, "bg.sqlite"),
    "NOTIFY_PREFS_STORE": os.path.join(_P9_DIR, "prefs.json"),
    "CHAT_PREFS_STORE": os.path.join(_P9_DIR, "chat_prefs.json"),
    "APP_SETTINGS_STORE": os.path.join(_P9_DIR, "app_settings.json"),
    "APPROVAL_POLICY_STORE": os.path.join(_P9_DIR, "approval_policy.json"),
    "SKILLS_STORE": os.path.join(_P9_DIR, "skills.sqlite"),
    "JOBS_STATE": os.path.join(_P9_DIR, "jobs.json"),
    "PUSH_STORE": os.path.join(_P9_DIR, "push.json"),
    "WEBPUSH_STORE": os.path.join(_P9_DIR, "webpush.json"),
    # Il server ntfy dell'impianto: nessun default nel codice (push.py).
    "NTFY_PUBLIC_BASE": "https://ntfy.example.com",
    # La casella dell'assistente nella config himalaya dei test (test_mail.py).
    "MAIL_AUTOREPLY_ACCOUNT": "eri",
    "NOTIFY_INBOX_STORE": os.path.join(_P9_DIR, "notifications.sqlite"),
    "MAIL_HIMALAYA_CONFIG": "/nonexistent/himalaya.toml", "HIMALAYA_BIN": "/nonexistent/himalaya",
    "MAIL_AUTOREPLY_STATE": os.path.join(_P9_DIR, "mail_autoreply.json"),
    "INTERNAL_TOKEN": "", "PUSH_ROUTE_SECRETS_FILE": "",
    # The approval sentence (mcp_client/action_text) would take a reply from the
    # fake LLM queue: off, except in the tests that turn it on.
    "APPROVAL_TEXT_TIMEOUT_S": "0",
    # P7: chiamate in un archivio temporaneo, worker spento (process_next a mano)
    "CALLS_STORE": os.path.join(_P9_DIR, "calls.sqlite"),
    "CALLS_AUDIO_DIR": os.path.join(_P9_DIR, "calls-audio"), "CALLS_WORKER": "0",
    "CALLS_RAW_STORE": os.path.join(_P9_DIR, "raw", "calls-raw.sqlite"),
    # P9 ops: nessuna chiave SSH -> stato_server non registrato (i test che lo
    # provano lo registrano con un SSH finto, tests/test_ops.py)
    "OPS_SSH_KEY": "/nonexistent/eri-ops", "OPS_TOKENS": "",
    "OPS_DEVICES_STORE": os.path.join(_P9_DIR, "ops_devices.sqlite"),
    # P9: memoria di fine conversazione, sweeper spento (i test chiamano
    # sweep() a mano). Its transcript is the conversation history below.
    "MEMORY_END_WORKER": "0",
    "MEMORY_END_SESSION": "on", "MEMORY_END_SESSION_MODE": "dry_run",
    # Conversation history (SPEC §16) in a temporary store. Auto titles
    # OFF: their LLM calls would consume the fake LLM queue of unrelated
    # tests (tests/test_history.py turns them on explicitly).
    "CHAT_HISTORY_STORE": os.path.join(_P9_DIR, "history.sqlite"),
    "CHAT_HISTORY_AUTO_TITLE": "0",
    # «Non va» (SPEC §152): temporary store, diagnosis run by the tests themselves
    "CHAT_FEEDBACK_STORE": os.path.join(_P9_DIR, "chat_feedback.sqlite"), "CHAT_FEEDBACK_AUTORUN": "0",
    # Custom agents (SPEC §17) in a temporary store
    "AGENTS_STORE": os.path.join(_P9_DIR, "agents.sqlite"),
    # MCP servers and scheduled tasks (SPEC §19-20): temporary stores, the
    # scheduler loop off (tests drive tick() with a mocked clock).
    "MCP_STORE": os.path.join(_P9_DIR, "mcp.sqlite"),
    "SCHEDULES_STORE": os.path.join(_P9_DIR, "schedules.sqlite"), "SCHEDULES_WORKER": "0",
    # In-chat timers (SPEC §33): temporary store, end loop off (tests call sweep())
    "IDEMPOTENCY_STORE": os.path.join(_P9_DIR, "idempotency.sqlite"),
    "TIMERS_STORE": os.path.join(_P9_DIR, "timers.sqlite"), "TIMERS_WORKER": "0",
    # ERI Note reminders (SPEC §188.2): temporary store, loop off (tests call sweep())
    "NOTE_REMINDERS_STORE": os.path.join(_P9_DIR, "note_reminders.json"), "NOTE_REMINDERS_WORKER": "0",
    # Follow-ups (SPEC §48): temporary store, loop off (tests call tick())
    "FOLLOWUPS_STORE": os.path.join(_P9_DIR, "followups.sqlite"), "FOLLOWUPS_WORKER": "0",
    # Check-ins (ERI Health therapies): temporary store, loop off (tests call sweep())
    "CHECKINS_STORE": os.path.join(_P9_DIR, "checkins.sqlite"), "CHECKINS_WORKER": "0",
    # The agents' mail ledger (SPEC §941.5F): never /data
    "MAIL_AGENT_LEDGER": os.path.join(_P9_DIR, "mail_agent_ledger.sqlite"),
    # Proactive ERI (SPEC §164): temporary store, loop off (tests call tick())
    "PROACTIVE_STORE": os.path.join(_P9_DIR, "proactive.sqlite"), "PROACTIVE_WORKER": "0",
    # Shared task lists (§36.9): temporary store, worker off (tests call sweep())
    "TASKS_SHARED_STORE": os.path.join(_P9_DIR, "tasks_shared.sqlite"), "TASKS_SHARED_WORKER": "0",
    # ERI Code (SPEC §25): temporary store, no watcher tasks (tests call handle())
    "CODE_STORE": os.path.join(_P9_DIR, "code.sqlite"), "CODE_WATCH": "0", "CODE_RUNNER_URL": "",
    "MODEL_REGISTRY_FILE": "",
    # Context budget (SPEC §34): no LiteLLM /model/info lookup in tests
    "CONTEXT_WINDOW_LOOKUP": "0",
    # ... and the window as configured (SPEC §142: the safety margin is tested on its own)
    "CONTEXT_MARGIN": "0",
    # ... and condensation in the turn (deterministic); the background pass
    # (harness review #7) is enabled by the tests that exercise it
    "CONTEXT_BG_CONDENSE": "0",
    # ERI Code P3: paid API models store (temporary), no memory sources
    # unless a test configures them
    "PAID_MODELS_STORE": os.path.join(_P9_DIR, "paid_models.sqlite"),
    # SPEC §217: restart counters in a temporary file, no loop-lag worker
    "LIFECYCLE_STORE": os.path.join(_P9_DIR, "lifecycle.json"), "LOOP_LAG_WORKER": "0",
    # SPEC §219: suspended turns that survive a restart (flag off unless a test sets it)
    "SUSPENDED_TURNS_STORE": os.path.join(_P9_DIR, "suspended_turns.sqlite"),
    "CODE_MEMORY_MCP_URL": "", "CODE_GRAPH_MCP_URL": "", "CODE_AGENTMEMORY_URL": "", "LITELLM_ADMIN_KEY": "",
})

from assist import auth, brain, config, http, orchestrator  # noqa: E402

# The tool REGISTRY is process-global and several tests register more tools into it (mail.register_all(),
# ops.register_all()... the himalaya binary is absent in CI, so they do not register at import). Without a
# reset they leak into whatever test the xdist worker runs next, so e.g. test_openai_compat's expected tool
# list depended on which files came before it. Import every assist module NOW (so import-time registration
# lands in the baseline, not in some test's rolled-back window) and put the registry back after each test FILE (module scope: some files
# register tools in their own module-scoped fixture and need them to last for the whole file).
import importlib as _importlib  # noqa: E402
import pkgutil as _pkgutil  # noqa: E402

import assist as _assist_pkg  # noqa: E402
from assist import tools as _tools_pkg  # noqa: E402

# Tools register at import time and not only from assist/tools/ (assist/hub/tools.py, assist/tickets/inbox.py...).
for _m in _pkgutil.walk_packages(_assist_pkg.__path__, "assist."):
    if not _m.name.endswith("__main__"):
        _importlib.import_module(_m.name)
_TOOLS_BASELINE = dict(_tools_pkg.REGISTRY)


@pytest.fixture(autouse=True, scope="module")
def _restore_tool_registry():
    yield
    if _tools_pkg.REGISTRY != _TOOLS_BASELINE:
        _tools_pkg.REGISTRY.clear()
        _tools_pkg.REGISTRY.update(_TOOLS_BASELINE)

TOKENS = {
    # sha256 non serve: il finto mem0 accetta qualunque hash e decide dal
    # token registrato in `fake.token_scopes` tramite la mappa hash->scope.
}


class Fake:
    def __init__(self):
        self.calls: List[httpx.Request] = []
        self.group_members: Optional[Dict[str, List[str]]] = None   # /v1/internal/groups/<g>/members (None = 404)
        self.llm_queue: List[Dict[str, Any]] = []
        self.llm_requests: List[dict] = []
        self.tokens: Dict[str, Dict[str, Any]] = {}   # hash -> verify response
        self.routes: Dict[str, Callable[[httpx.Request], httpx.Response]] = {}
        self.verify_down = False
        self.stt_text = "Che tempo fa domani?"
        self.tts_requests: List[dict] = []
        # registry of /v1/users/ (None = the default one below)
        self.users: Any = None

    def add_token(self, token: str, scope: str, allowed: List[str], name="t"):
        import hashlib
        h = hashlib.sha256(token.encode()).hexdigest()
        self.tokens[h] = {"valid": True, "name": name, "user_scope": scope,
                          "allowed_scopes": allowed, "primary": "erin"}

    def llm_reply(self, content: str = "", tool_calls=None):
        msg: Dict[str, Any] = {"role": "assistant", "content": content}
        if tool_calls:
            msg["tool_calls"] = [{"id": f"call_{i}", "type": "function",
                                  "function": {"name": n, "arguments": json.dumps(a)}}
                                 for i, (n, a) in enumerate(tool_calls)]
        self.llm_queue.append({"choices": [{"message": msg}],
                               "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    def paths(self) -> List[str]:
        return [f"{r.method} {r.url.host}{r.url.path}" for r in self.calls]

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        host, path = req.url.host, req.url.path
        if _is_ip(host) and not _is_ip(_host_header(req)):
            # A request pinned to a vetted IP (netguard: read_url, MCP) keeps
            # the name in `Host`: route it by the name, like the real server.
            host = _host_header(req)
        if host == "mem0" and path == "/v1/mcp-tokens/verify":
            if self.verify_down:
                return httpx.Response(500)
            h = json.loads(req.content)["token_hash"]
            return httpx.Response(200, json=self.tokens.get(
                h, {"valid": False, "name": None, "user_scope": None}))
        if host == "mem0" and path.startswith("/v1/internal/groups/") and path.endswith("/members"):
            g = path.split("/")[4]
            if self.group_members is None or g not in self.group_members:
                return httpx.Response(404)
            return httpx.Response(200, json={"group": g, "members": self.group_members[g]})
        if host == "mem0" and path == "/v1/users/" and self.users is not None:
            return httpx.Response(200, json={"primary": self.users[0]["user_id"],
                                             "results": self.users})
        if host == "mem0" and path == "/v1/users/":
            return httpx.Response(200, json={"primary": "erin", "results": [
                {"user_id": "erin", "display_name": "Erin", "kind": "human",
                 "memberships": ["family"]},
                {"user_id": "cleo", "display_name": "Cleo", "kind": "human",
                 "memberships": ["family"]},
                {"user_id": "family", "display_name": "Famiglia", "kind": "shared"},
                {"user_id": "assistant", "display_name": "Assistant", "kind": "agent"}]})
        if host == "llm" and path == "/v1/audio/transcriptions":
            return httpx.Response(200, json={"text": self.stt_text})
        if host == "llm" and path == "/v1/audio/speech":
            self.tts_requests.append(json.loads(req.content))
            return httpx.Response(200, content=wav_bytes(0.05), headers={"content-type": "audio/wav"})
        if host == "llm" and path == "/v1/chat/completions":
            body = json.loads(req.content)
            self.llm_requests.append(body)
            if body.get("stream"):
                return httpx.Response(200, content=sse(self.llm_queue.pop(0) if self.llm_queue else None),
                                      headers={"content-type": "text/event-stream"})
            if not self.llm_queue:
                return httpx.Response(200, json={"choices": [{"message": {
                    "role": "assistant", "content": "ok"}}], "usage": {}})
            return httpx.Response(200, json=self.llm_queue.pop(0))
        key = f"{req.method} {host}{path}"
        if key in self.routes:
            return self.routes[key](req)
        if host == "mem0" and path == "/v1/memories/search/":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404, json={"detail": "not mocked: " + key})


def _is_ip(host: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address((host or "").strip("[]"))
        return True
    except ValueError:
        return False


def _host_header(req: httpx.Request) -> str:
    h = req.headers.get("host", "")
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def wav_bytes(seconds: float, rate: int = 24000) -> bytes:
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * int(rate * seconds))
    return buf.getvalue()


def sse(item) -> bytes:
    """Risposta in streaming OpenAI a partire da una voce di llm_queue."""
    msg = (item or {"choices": [{"message": {"content": "ok"}}]})["choices"][0]["message"]
    events = []
    thought = msg.get("reasoning_content") or ""
    for i in range(0, len(thought), 9):
        events.append({"choices": [{"delta": {"reasoning_content": thought[i:i + 9]}}]})
    content = msg.get("content") or ""
    for i in range(0, len(content), 7):
        events.append({"choices": [{"delta": {"content": content[i:i + 7]}}]})
    for i, tc in enumerate(msg.get("tool_calls") or []):
        events.append({"choices": [{"delta": {"tool_calls": [dict(tc, index=i)]}}]})
    finish = ((item or {}).get("choices") or [{}])[0].get("finish_reason")
    if finish:
        events.append({"choices": [{"delta": {}, "finish_reason": finish}]})
    events.append({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    return ("".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n").encode()


def pytest_configure(config):
    config.addinivalue_line(
        "markers", 'lang(code): run the test with ASSIST_LANG=<code> (default: unset, i.e. the product default "en")')


@pytest.fixture(autouse=True)
def _mail_bot_cap_state(tmp_path, monkeypatch):
    """The shared daily ceiling of unattended mail keeps a small state file: one per test, never the host's /data."""
    monkeypatch.setenv("MAIL_BOT_CAP_STATE", str(tmp_path / "mail_bot_cap.json"))
    monkeypatch.delenv("MAIL_BOT_MAX_PER_DAY", raising=False)
    yield


@pytest.fixture(autouse=True)
def _server_language(request, monkeypatch):
    """The suite runs on the product default (English): `ASSIST_LANG` and the older `CHAT_HISTORY_LANG`
    are removed (the development container may set them) unless the test carries `@pytest.mark.lang("it")`.
    `assist.lang.default_lang()` reads the environment on every call (no cache), so setting and
    restoring the variable here is the whole switch; `pytest.mark.parametrize` + `lang` works too
    via `monkeypatch.setenv` in the test itself. Deliberately Italian tests are the Italian sanity
    suite (tests/test_lang_it_sanity.py), which CI also runs once with ASSIST_TEST_LANG=it."""
    monkeypatch.delenv("ASSIST_LANG", raising=False)
    monkeypatch.delenv("CHAT_HISTORY_LANG", raising=False)
    suite = os.environ.get("ASSIST_TEST_LANG")        # CI's Italian sanity step: the whole process on `it`
    if suite:
        monkeypatch.setenv("ASSIST_LANG", suite)
    m = request.node.get_closest_marker("lang")
    if m:
        monkeypatch.setenv("ASSIST_LANG", m.args[0])
    yield


@pytest.fixture(autouse=True)
def _fresh_registry_cache():
    """The registry decides the primary user (authz, SPEC §39.5): a cache
    left by a previous test must never decide who the owner is in the next."""
    brain.reset_cache()
    from assist import lifecycle
    lifecycle.reset()           # SPEC §217: no draining flag or counters from another test
    for _f in ("LIFECYCLE_STORE", "SUSPENDED_TURNS_STORE"):
        try:
            os.remove(os.environ[_f])
        except (KeyError, OSError):
            pass
    yield
    lifecycle.reset()


@pytest.fixture(autouse=True)
def _web_search_isolated(monkeypatch, tmp_path):
    """SPEC §931: the web search result cache is off and its stores are private to the test, so
    an answer (or a counter) left by another test never decides this one. Tests of the cache turn it on."""
    from assist import websearch
    monkeypatch.setenv("WEB_SEARCH_CACHE_TTL_S", "0")
    monkeypatch.setenv("WEB_SEARCH_FALLBACK_STORE", str(tmp_path / "ws_counts.json"))
    monkeypatch.setenv("WEB_SEARCH_CACHE_STORE", str(tmp_path / "ws_cache.json"))
    websearch.reset_fallback()
    yield


@pytest.fixture(autouse=True)
def _fresh_rate_limits(monkeypatch):
    """SPEC §909: counters from another test must never count against this one."""
    from assist import ratelimit
    for _t in ratelimit.TIERS:
        monkeypatch.delenv(f"ASSIST_RATE_{_t.upper()}", raising=False)
    ratelimit.reset()
    yield
    ratelimit.reset()


@pytest.fixture(autouse=True)
def _no_reader_backoff(monkeypatch):
    """Research readers retry with a backoff (SPEC §76.6): no real sleeping in tests."""
    from assist import research_read

    async def _now(_s):
        return None
    monkeypatch.setattr(research_read, "_sleep", _now)


@pytest.fixture(autouse=True)
def _idempotency_store(tmp_path, monkeypatch):
    """SPEC §218: a fresh key store per test, so a guarded tool called with the
    same arguments by two tests never replays the first one's result."""
    from assist import idempotency
    monkeypatch.setenv("IDEMPOTENCY_STORE", str(tmp_path / "idempotency.sqlite"))
    idempotency._SECRET.clear()
    idempotency._last_sweep = 0.0
    monkeypatch.setenv("SECRETARY_STORE", str(tmp_path / "secretary.jsonl"))   # never the host's /data
    monkeypatch.setenv("MAIL_INTAKE_STATE", str(tmp_path / "mail_intake_state.json"))
    yield


@pytest.fixture(autouse=True)
def _notify_delivery_off(monkeypatch):
    """SPEC §775: the digest and the content dedup are production defaults; the suites that test a push going
    out must not wait for a slot or be swallowed as a duplicate. `test_notify_delivery.py` turns them on."""
    monkeypatch.setenv("NOTIFY_DIGEST", "0")
    monkeypatch.setenv("NOTIFY_DEDUPE_S", "0")


@pytest.fixture
def fake():
    f = Fake()
    config.reset()
    http.reset(httpx.MockTransport(f.handler))
    auth.reset_cache()
    brain.reset_cache()
    from assist import push as _push
    _push.reset_token_cache()
    from assist import notes_backend as _nb
    _nb.reset_cache()
    orchestrator.SESSIONS.clear()
    from assist.tools import home
    from assist.tools import web as _web
    _web.reset()
    home.reset_cache()      # cache di 2 s degli stati HA (e delle stanze): mai fra un test e l'altro
    from assist.channels import identity
    identity.set_config(None)
    from assist.history import service as history
    history.store().execute("DELETE FROM conversations")   # cascades to messages and episodes
    history.store().execute("DELETE FROM projects")
    history.store().execute("DELETE FROM settings")
    history.store().execute("DELETE FROM turn_runs")
    from assist import turns
    turns.reset()
    from assist import autoresume as _autoresume
    _autoresume.reset()
    from assist import context as _context
    _context.reset()
    from assist import docstores as _docstores
    from assist.tasks import resolve as _task_resolve
    _docstores.reset_cache()
    _task_resolve.reset_cache()
    from assist.tasks import shared as _task_shared
    _task_shared.reset_cache()
    for _t in ("task_pending_shares", "task_notify_prefs", "task_notify_events", "task_notify_sent",
               *_task_shared.EXT_TABLES):
        _task_shared._rows(f"DELETE FROM {_t}")
    from assist.tasks import external as _task_external
    _task_external.reset()
    # SPEC §117: the agents decide the roster and the offer of consult_agent:
    # never carried over from another test
    from assist.agents import service as _agents
    _agents.store()._rows("DELETE FROM agents")
    yield f
    http.reset(None)


@pytest.fixture
def client(fake):
    from fastapi.testclient import TestClient
    from assist.main import app
    with TestClient(app) as c:
        yield c


def bearer(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


# ── an in-memory task store (SPEC §36) ──────────────────────────────────────
# For tests that need SOME task store behind task_list/task_add/task_update
# and /v1/app/tasks, without a fake Nextcloud: every user resolves to it.

class MemTasks:
    name = "memory"

    def __init__(self, rows):
        from assist.tasks.backend import Capabilities
        from assist.tasks.model import Task, TaskList
        self.capabilities = Capabilities(sharing=False)
        self.inbox = TaskList(id="inbox", name="Inbox")
        self.rows = {str(r["id"]): Task(id=str(r["id"]), list_id="inbox", title=r["title"],
                                        priority=r.get("priority", 0), due=r.get("due"),
                                        done=r.get("done", False), notes=r.get("notes", ""))
                     for r in rows}
        self.list_calls = []
        self.fail = False
        self._next = 100

    def task(self, title):
        return next(t for t in self.rows.values() if t.title == title)

    async def lists(self):
        from assist.errors import ApiError
        self.list_calls.append(1)
        if self.fail:
            raise ApiError(502, "tasks.provider_error", "task store down")
        return [self.inbox]

    async def tasks(self, list_id):
        return list(self.rows.values())

    async def get(self, list_id, task_id):
        return self.rows[task_id]

    async def create(self, list_id, task):
        self._next += 1
        task.id, task.list_id = str(self._next), list_id
        self.rows[task.id] = task
        return task

    async def update(self, list_id, task_id, changes, if_match=None):
        from assist.tasks.model import apply_changes
        self.rows[task_id] = apply_changes(self.rows[task_id], changes)
        return self.rows[task_id]

    async def delete(self, list_id, task_id, if_match=None):
        self.rows.pop(task_id)


@pytest.fixture
def mem_tasks(monkeypatch):
    """`store = mem_tasks([{"id": 7, "title": "…"}])`: every user's task store."""
    from assist.tasks import resolve

    def install(rows=()):
        store = MemTasks(rows)

        async def _resolve(user_id):
            return resolve.Resolved(store, "memory")
        monkeypatch.setattr(resolve, "resolve", _resolve)
        return store
    return install


# ── shared task lists (§36.9): a fictional household on a fake Nextcloud ────
# Used by tests/test_tasks_shared.py and tests/test_tasks_external.py:
# `owner` (primary, nothing linked), `alice` and `bob` (linked), `carol`
# (links later), `dave` (linked, never a member), `team` (shared account),
# `bot` (agent). No network.

@pytest.fixture
def home(fake, tmp_path, monkeypatch):
    from fake_caldav import FakeCalDav
    fake.users = [
        {"user_id": "owner", "display_name": "Owner", "kind": "human"},
        {"user_id": "alice", "display_name": "Alice Rossi", "kind": "human", "is_admin": True},
        {"user_id": "bob", "display_name": "Bob", "kind": "human"},
        {"user_id": "carol", "display_name": "Carol", "kind": "human"},
        {"user_id": "dave", "display_name": "Dave", "kind": "human"},
        {"user_id": "team", "display_name": "Team", "kind": "shared"},
        {"user_id": "bot", "display_name": "Bot", "kind": "agent"},
    ]
    for u in ("alice", "bob", "carol", "dave", "team", "owner"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    linked = {"alice": {"url": "http://dav", "user": "alice", "password": "pa"},
              "bob": {"url": "http://dav", "user": "bob", "password": "pb"},
              "dave": {"url": "http://dav", "user": "dave", "password": "pd"}}
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": dict(linked)})
    server = FakeCalDav({"alice": "pa", "bob": "pb", "carol": "pc", "dave": "pd"})
    server.display.update({"alice": "Alice Rossi"})
    server.add_calendar("alice", "inbox", "Inbox")
    server.add_calendar("bob", "tasks", "Tasks")
    server.add_calendar("carol", "mine", "Mine")
    server.add_calendar("dave", "tasks", "Tasks")
    orig = fake.handler
    pushes = {"alice": [], "bob": [], "carol": [], "dave": []}

    def handler(req):
        if req.url.host == "dav":
            return server.httpx_handler(req)
        return orig(req)
    from assist import http, push
    http.reset(httpx.MockTransport(handler))
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    push.reset()
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": u, "device_id": f"d-{u}", "instance": "", "app": "tasks", "endpoint": f"https://ntfy.example.com/up{u}?up=1",
         "updated": 1, "created": 1} for u in ("alice", "bob", "carol", "dave")]}))
    for u in pushes:
        fake.routes[f"POST ntfy.example.com/up{u}"] = (
            lambda u: lambda r: (pushes[u].append(json.loads(r.content)), httpx.Response(200))[1])(u)

    def link(user, pwd):
        linked[user] = {"url": "http://dav", "user": user, "password": pwd}
        from assist import docstores
        from assist.tasks import resolve
        docstores.reset_cache()
        resolve.reset_cache()

    yield type("Home", (), {"server": server, "pushes": pushes, "link": staticmethod(link)})
    push.reset()


@pytest.fixture(autouse=True)
def _mail_card_store(tmp_path, monkeypatch):
    """SPEC §263: a fresh email-card store per test; a short undo window."""
    monkeypatch.setenv("MAIL_CARD_STORE", str(tmp_path / "mail_cards.sqlite"))
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "0.3")
    yield


# ── optional bundles (not part of the shipped image) ────────────────────────
BUNDLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bundles")


@pytest.fixture
def tarot_bundle(monkeypatch):
    """The optional Tarot bundle (brain-assist/bundles/tarot) switched on the documented way: its preset
    directory appended to AGENT_PRESETS_DIR, its Tool sources template in MCP_EXTRA_TEMPLATES_FILE, its
    sub-packs in TOOL_SUBPACKS_FILE. Nothing of it is loaded without this fixture."""
    from assist.mcp_client import templates
    root = os.path.normpath(os.path.join(BUNDLES, "tarot"))
    repo = os.path.normpath(os.path.join(BUNDLES, "..", ".."))
    dirs = [os.path.join(repo, "brain-assist", "presets")]
    dirs += sorted(glob.glob(os.path.join(repo, "integrations", "*", "agent")))
    dirs.append(os.path.join(root, "presets"))
    monkeypatch.setenv("AGENT_PRESETS_DIR", os.pathsep.join(dirs))
    monkeypatch.setenv("TOOL_SUBPACKS_FILE", os.path.join(root, "subpacks.json"))
    before = list(templates.TEMPLATES)
    templates.load_extra(os.path.join(root, "mcp-template.json"))
    try:
        yield root
    finally:
        templates.TEMPLATES[:] = before


# The mail loops read a message first and export its raw trace only for a sender that needs provenance (`himalaya.add_raw_trace`). Tests that
# hand the loop a ready-made Message keep its trace headers as they are; the modules that exercise the real export keep the real function.
_REAL_TRACE = {"test_mail_raw_trace", "test_mail", "test_mail_headers_end_to_end", "test_mail_trust_hardening"}


@pytest.fixture(autouse=True)
def _mail_trace_passthrough(request, monkeypatch):
    if request.module.__name__.split(".")[-1] in _REAL_TRACE:
        return
    try:
        from assist import himalaya
    except Exception:  # noqa: BLE001 - the module under test may not need it
        return

    async def passthrough(acc, mid, m, *, folder="INBOX"):
        return m
    monkeypatch.setattr(himalaya, "add_raw_trace", passthrough)


@pytest.fixture
def frozen_dates(monkeypatch):
    """Freeze the clock that assist.dates uses as "today" (2026-10-07 12:00, Paris).
    Tests with fixed dates in the text ("domenica 4 ottobre", no year) need it:
    the year is printed only when it differs from the current one."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from assist import dates
    fixed = datetime(2026, 10, 7, 12, 0, tzinfo=ZoneInfo("Europe/Paris"))
    monkeypatch.setattr(dates, "_now", lambda now, zone: (now or fixed).astimezone(zone))
    return fixed
