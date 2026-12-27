# SPDX-License-Identifier: MPL-2.0
"""P9 ops — azioni di scrittura sull'host con approvazione dal telefono.

Nessun SSH vero (`ops.RUNNER` finto) e, salvo un test, nessuna notifica vera
(`notify.notify` finto che registra il payload). Si prova soprattutto che il
modello non possa autoapprovarsi: lo strumento non esegue, non restituisce
id/nonce, un «sì» in chat non approva, e l'endpoint accetta solo il token
dell'app del proprietario, una volta sola, entro la scadenza, col nonce giusto.
"""
import asyncio
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from pathlib import Path

import httpx
import pytest

from assist import approvals, notify, orchestrator, push
from assist.auth import Principal
from assist.tools import CANONICAL, REGISTRY, ToolContext, visible
from assist.tools import ops, ops_azione

from conftest import bearer

ERIN = Principal("erin", ("erin", "family"), "app-erin", "erin+family", display_name="Erin")
KEY = bytes(range(32))
PATCH = Path(__file__).resolve().parents[2] / "docs" / "examples" / "ops-broker" / "hermes-ops-approvazione.patch"


class FakeSSH:
    def __init__(self):
        self.calls = []
        self.reply = (0, b"llama-swap: running\n", b"")
        self.raise_exc = None

    async def __call__(self, argv, timeout):
        self.calls.append((list(argv), timeout))
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.reply


class FakeNotify:
    def __init__(self, delivered=True):
        self.sent = []
        self.delivered = delivered

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user": user_id, "payload": payload, "channel": channel,
                          "category": category, "source": source, "app": app})
        return notify.DeliveryResult(user_id=user_id, category=category or "job",
                                     requested=channel or "push", delivered=self.delivered,
                                     notification_id="n1" if self.delivered else None,
                                     error=None if self.delivered else "push: no registration")


@pytest.fixture
def env(tmp_path, monkeypatch):
    kf = tmp_path / "approval.key"
    kf.write_text(KEY.hex())
    os.chmod(kf, 0o600)
    monkeypatch.setenv("OPS_APPROVAL_KEY_FILE", str(kf))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-erin")
    monkeypatch.delenv("OPS_TOKENS", raising=False)
    monkeypatch.delenv("OPS_OWNERS", raising=False)
    monkeypatch.delenv("OPS_APPROVAL_TTL_S", raising=False)
    ssh = FakeSSH()
    monkeypatch.setattr(ops, "RUNNER", ssh)
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    had = ops_azione.TOOL_NAME in REGISTRY
    ops_azione.register_all()
    yield {"ssh": ssh, "notify": fn, "key": kf, "tmp": tmp_path}
    if not had:
        REGISTRY.pop(ops_azione.TOOL_NAME, None)


def tool(args, p=ERIN, channel=None, session=None):
    ctx = ToolContext(principal=p, channel=dict(channel or {}), session=session)
    return asyncio.run(ops_azione._azione_server(ctx, args)), ctx


def last_request(env):
    return env["notify"].sent[-1]["payload"]["approval"]


def tokens(fake):
    fake.add_token("sbmcp_app", "erin+family", ["erin", "family"], name="app-erin")
    fake.add_token("sbmcp_hermes", "erin+family", ["erin", "family"], name="hermes-erin")
    fake.add_token("sbmcp_all", "all", ["all"], name="app-erin")
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"], name="app-cleo")


def wait_status(client, aid, h, not_in=("approved",), timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = client.get(f"/v1/app/approvals/{aid}", headers=h).json()
        if d["status"] not in not_in:
            return d
        time.sleep(0.02)
    raise AssertionError(f"stato fermo a {d['status']}")


# ── configurazione e visibilita' ────────────────────────────────────────────

def test_not_registered_by_default():
    # conftest: nessuna chiave SSH ne' chiave delle approvazioni
    assert ops_azione.TOOL_NAME not in REGISTRY
    assert not approvals.configured()


def test_last_in_canonical_and_in_ops_group():
    from assist.router import route
    from assist.tools.agenda import AGENDA_TOOL_NAMES
    # last of the P9 tools; only ERI Agenda (SPEC §35), nearby_places
    # (SPEC §40), load_skill (SPEC §42), whatsapp_trust (2026-10-22),
    # offline knowledge (Kiwix), offline routing (Valhalla), document
    # listing/count (RAG) and structured extraction (SPEC §120) were
    # appended after it
    from assist.tools.booking import BOOKING_TOOL_NAMES
    assert CANONICAL[CANONICAL.index("azione_server") + 1:] == AGENDA_TOOL_NAMES + BOOKING_TOOL_NAMES + [   # ERI Booking: SPEC 952
        "nearby_places", "load_skill", "whatsapp_trust", "cerca_wiki", "leggi_wiki",
        "percorso", "isocrona", "piano_lavoro", "github_repo",
        "elenca_documenti", "conta_documenti", "estrai_da_documenti", "save_skill",   # save_skill: §159
        "python", "leggi_documento",   # leggi_documento: §163
        "camera_privacy",   # camera privacy mode: §187
        "generate_image",   # picture generation: §711
        "hub_search", "hub_describe", "hub_propose_install",   # the public Hub: §852
        "server_files",   # find/read the server folders without a project link
        "send_whatsapp_to_contact"]   # WhatsApp to another person, two-step, off by default
    assert "ops" in route("riavvia il container eri-brain-api").groups


def test_key_must_be_600_regular_file(env, tmp_path):
    assert approvals.configured()
    os.chmod(env["key"], 0o644)
    assert approvals.load_key() is None and not approvals.configured()
    os.chmod(env["key"], 0o600)
    link = tmp_path / "link.key"
    link.symlink_to(env["key"])
    os.environ["OPS_APPROVAL_KEY_FILE"] = str(link)
    assert approvals.load_key() is None
    os.environ["OPS_APPROVAL_KEY_FILE"] = str(env["key"])
    env["key"].write_text("ab" * 8)            # 8 byte: troppo corta
    assert approvals.load_key() is None


def test_needs_explicit_approver_tokens(env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    assert not approvals.configured()
    text, _ = tool({"verbo": "restart", "argomento": "llama-swap"})
    assert "not configured" in text and not env["notify"].sent


def test_only_owner_sees_the_tool(env):
    cleo = Principal("cleo", ("cleo",), "app-cleo", "cleo")
    master = Principal("erin", ("erin", "cleo"), "master", "all", unrestricted=True)
    assert visible(["azione_server"], ERIN) == ["azione_server"]
    assert visible(["azione_server"], cleo) == []
    assert visible(["azione_server"], master) == []
    text, _ = tool({"verbo": "restart", "argomento": "llama-swap"}, channel={"role": "secretary"})
    assert text == ops_azione.DENIED and not env["notify"].sent


# ── lo strumento: crea, notifica, NON esegue ────────────────────────────────

def test_tool_creates_request_notifies_and_executes_nothing(env):
    text, ctx = tool({"verbo": "restart", "argomento": "llama-swap"}, channel={"channel": "whatsapp"})
    assert "NOTHING has been done" in text and "riavviare llama-swap" in text
    assert env["ssh"].calls == []                       # nessun giro SSH
    sent = env["notify"].sent[-1]
    assert sent["category"] == "approval" and sent["channel"] == "push"
    p = sent["payload"]
    assert p["title"] == "ERI vuole riavviare llama-swap"
    assert "{}" not in p["body"] and "llama-swap" in p["body"]
    assert sent["app"] == "brain"                        # server actions: Second Brain
    assert p["deep_link"].startswith("brain://approvals/")
    a = p["approval"]
    assert re.fullmatch(r"[0-9a-f]{32}", a["id"]) and re.fullmatch(r"[0-9a-f]{32}", a["nonce"])
    assert a["verb"] == "restart" and a["arg"] == "llama-swap" and "whatsapp" in a["requester"]
    assert 880 <= a["expires"] - time.time() <= 901           # 15 min (2026-10-25)
    # il modello non riceve NULLA con cui approvare
    assert a["nonce"] not in text and a["id"] not in text
    assert a["nonce"] not in p["body"] and a["nonce"] not in p["title"]
    # e non c'e' una scheda Si'/No da confermare in chat
    assert ctx.confirm is None
    row = approvals.get(a["id"])
    assert row["status"] == "pending" and row["channel"] == "whatsapp"


@pytest.mark.parametrize("args,frag", [
    ({"verbo": "restart", "argomento": "hermes"}, "non ammesso"),
    ({"verbo": "restart", "argomento": "immich_server"}, "non ammesso"),
    ({"verbo": "restart", "argomento": "llama-swap; reboot"}, "non ammesso"),
    ({"verbo": "pi-session", "argomento": "x"}, "verbo non ammesso"),
    ({"verbo": "compose-down", "argomento": "second_brain"}, "verbo non ammesso"),
    ({"verbo": "prune-images", "argomento": "x"}, "verbo non ammesso"),
    ({"verbo": "confirm", "argomento": "47K"}, "verbo non ammesso"),
    ({"verbo": "approvato", "argomento": "x"}, "verbo non ammesso"),
    ({"verbo": "compose-up", "argomento": "../etc"}, "non valido"),
    ({"verbo": "compose-up", "argomento": "-f"}, "non valido"),
    ({"verbo": "compose-up", "argomento": "a b"}, "non valido"),
    ({"verbo": "model-load", "argomento": "qualunque"}, "non ammesso"),
    ({"verbo": "restart"}, "vuole l'argomento"),
])
def test_bad_args_never_notify(env, args, frag):
    text, _ = tool(args)
    assert frag in text, text
    assert not env["notify"].sent and not env["ssh"].calls


def test_duplicate_and_too_many(env):
    tool({"verbo": "restart", "argomento": "llama-swap"})
    text, _ = tool({"verbo": "restart", "argomento": "llama-swap"})
    assert "already pending" in text and len(env["notify"].sent) == 1
    tool({"verbo": "restart", "argomento": "litellm"})
    tool({"verbo": "restart", "argomento": "eri-brain-api"})
    text, _ = tool({"verbo": "restart", "argomento": "eri-brain-ingest"})
    assert "too many requests" in text and len(env["notify"].sent) == 3


def test_rate_limit_even_after_denials(env):
    """Un modello che richiede in ciclo dopo ogni «Nega» si ferma a MAX_PER_WINDOW."""
    for _ in range(approvals.MAX_PER_WINDOW):
        tool({"verbo": "restart", "argomento": "llama-swap"})
        approvals._write("UPDATE approvals SET status='denied' WHERE status='pending'")
    text, _ = tool({"verbo": "restart", "argomento": "llama-swap"})
    assert "too many requests" in text
    assert len(env["notify"].sent) == approvals.MAX_PER_WINDOW


def test_undelivered_notification_cancels_request(env):
    env["notify"].delivered = False
    text, _ = tool({"verbo": "restart", "argomento": "llama-swap"})
    assert "cancelled" in text and "Nothing was done" in text
    aid = last_request(env)["id"]
    assert approvals.get(aid)["status"] == "cancelled"


# ── l'endpoint: l'UNICO punto che approva ───────────────────────────────────

def test_approve_executes_once_with_signed_broker_command(client, fake, env):
    tokens(fake)
    tool({"verbo": "restart", "argomento": "llama-swap"})
    a = last_request(env)
    h = bearer("sbmcp_app")
    pend = client.get("/v1/app/approvals?status=pending", headers=h).json()["results"]
    assert [x["id"] for x in pend] == [a["id"]] and pend[0]["nonce"] == a["nonce"]
    r = client.post(f"/v1/app/approvals/{a['id']}", headers=h,
                    json={"decision": "approve", "nonce": a["nonce"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and "nonce" not in r.json()
    d = wait_status(client, a["id"], h)
    assert d["status"] == "executed" and d["rc"] == 0 and "nonce" not in d
    assert len(env["ssh"].calls) == 1
    argv, timeout = env["ssh"].calls[0]
    cmd = argv[-1]
    m = re.fullmatch(r"approvato ([0-9a-f]{32}) ([0-9]{10}) ([0-9a-f]{64}) restart llama-swap", cmd)
    assert m and m.group(1) == a["id"]
    exp = int(m.group(2))
    assert 0 < exp - time.time() <= approvals.BROKER_TTL_S + 1
    want = hmac.new(KEY, f"v1|brain-assist|{a['id']}|restart|llama-swap|{exp}".encode(),
                    hashlib.sha256).hexdigest()
    assert m.group(3) == want
    assert "--" in argv and argv[argv.index("--") + 1] == "root@192.0.2.10"
    # esito come notifica successiva, stessa richiesta
    out = env["notify"].sent[-1]
    assert out["payload"]["type"] == "approval_result" and out["payload"]["title"].startswith("Fatto")
    assert out["payload"]["approval"] == {"id": a["id"], "status": "executed"}
    # USO SINGOLO: il secondo «Approva» non riesegue
    r2 = client.post(f"/v1/app/approvals/{a['id']}", headers=h,
                     json={"decision": "approve", "nonce": a["nonce"]})
    assert r2.status_code == 409 and len(env["ssh"].calls) == 1
    assert client.get("/v1/app/approvals?status=pending", headers=h).json()["results"] == []


def test_other_tokens_of_the_same_owner_cannot_approve(client, fake, env):
    """Un altro agente (Hermes, Open WebUI) con un token di Erin NON approva:
    solo i nomi in OPS_APPROVER_TOKENS. Ne' un token `all`."""
    tokens(fake)
    tool({"verbo": "restart", "argomento": "llama-swap"})
    a = last_request(env)
    for tok in ("sbmcp_hermes", "sbmcp_all"):
        r = client.post(f"/v1/app/approvals/{a['id']}", headers=bearer(tok),
                        json={"decision": "approve", "nonce": a["nonce"]})
        assert r.status_code == 403 and r.json()["error"]["code"] == "approvals.forbidden", r.text
        assert client.get("/v1/app/approvals", headers=bearer(tok)).status_code == 403
    assert approvals.get(a["id"])["status"] == "pending" and not env["ssh"].calls
    assert client.post(f"/v1/app/approvals/{a['id']}", json={"decision": "approve",
                       "nonce": a["nonce"]}).status_code == 401


def test_wrong_owner_sees_nothing(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_OWNERS", "erin,cleo")
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-erin,app-cleo")
    tokens(fake)
    tool({"verbo": "restart", "argomento": "llama-swap"})
    a = last_request(env)
    hc = bearer("sbmcp_cleo")
    r = client.post(f"/v1/app/approvals/{a['id']}", headers=hc,
                    json={"decision": "approve", "nonce": a["nonce"]})
    assert r.status_code == 404
    assert client.get(f"/v1/app/approvals/{a['id']}", headers=hc).status_code == 404
    assert client.get("/v1/app/approvals", headers=hc).json()["results"] == []
    assert approvals.get(a["id"])["status"] == "pending" and not env["ssh"].calls


def test_wrong_nonce_three_times_cancels(client, fake, env):
    tokens(fake)
    tool({"verbo": "restart", "argomento": "llama-swap"})
    a = last_request(env)
    h = bearer("sbmcp_app")
    for _ in range(3):
        r = client.post(f"/v1/app/approvals/{a['id']}", headers=h,
                        json={"decision": "approve", "nonce": "0" * 32})
        assert r.status_code == 403 and r.json()["error"]["code"] == "approvals.nonce"
    assert approvals.get(a["id"])["status"] == "cancelled"
    r = client.post(f"/v1/app/approvals/{a['id']}", headers=h,
                    json={"decision": "approve", "nonce": a["nonce"]})
    assert r.status_code == 409 and not env["ssh"].calls


def test_expired_is_410_and_never_executes(client, fake, env):
    tokens(fake)
    tool({"verbo": "restart", "argomento": "llama-swap"})
    a = last_request(env)
    with sqlite3.connect(os.environ["OPS_APPROVALS_STORE"]) as c:
        c.execute("UPDATE approvals SET expires=? WHERE id=?", (time.time() - 1, a["id"]))
    r = client.post(f"/v1/app/approvals/{a['id']}", headers=bearer("sbmcp_app"),
                    json={"decision": "approve", "nonce": a["nonce"]})
    assert r.status_code == 410
    assert approvals.get(a["id"])["status"] == "expired" and not env["ssh"].calls
    # una scaduta non conta piu' fra le «in attesa»: se ne puo' chiedere un'altra
    text, _ = tool({"verbo": "restart", "argomento": "llama-swap"})
    assert "sent to Erin's phone" in text


def test_deny_flow(client, fake, env):
    tokens(fake)
    tool({"verbo": "model-unload", "argomento": "bge-m3"})
    a = last_request(env)
    h = bearer("sbmcp_app")
    r = client.post(f"/v1/app/approvals/{a['id']}", headers=h,
                    json={"decision": "deny", "nonce": a["nonce"]})
    assert r.status_code == 200 and r.json()["status"] == "denied"
    assert not env["ssh"].calls
    out = env["notify"].sent[-1]["payload"]
    assert out["title"] == "Negato: scaricare il modello bge-m3"
    assert out["approval"]["status"] == "denied"
    assert client.post(f"/v1/app/approvals/{a['id']}", headers=h,
                       json={"decision": "approve", "nonce": a["nonce"]}).status_code == 409


def test_bad_decision_rejected(client, fake, env):
    tokens(fake)
    tool({"verbo": "restart", "argomento": "llama-swap"})
    a = last_request(env)
    r = client.post(f"/v1/app/approvals/{a['id']}", headers=bearer("sbmcp_app"),
                    json={"decision": "yes", "nonce": a["nonce"]})
    assert r.status_code == 422 and approvals.get(a["id"])["status"] == "pending"
    assert client.get("/v1/app/approvals?status=boh", headers=bearer("sbmcp_app")).status_code == 422


def test_not_configured_endpoint_is_503(client, fake, env, monkeypatch):
    tokens(fake)
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    assert client.get("/v1/app/approvals", headers=bearer("sbmcp_app")).status_code == 503


@pytest.mark.parametrize("reply,status,frag", [
    ((64, b"", b"hermes-ops: rifiutato (azione troppo ravvicinata). Usa 'help'\n"), "failed", "rifiutato dal broker"),
    ((70, b"errore docker\n", b""), "failed", "fallito sull'host"),
    ((75, b"", b""), "failed", "fail-closed"),
    ((255, b"", b"ssh: connect to host refused\n"), "failed", "SSH non riuscita"),
])
def test_broker_exit_codes(client, fake, env, reply, status, frag):
    tokens(fake)
    env["ssh"].reply = reply
    tool({"verbo": "restart", "argomento": "litellm"})
    a = last_request(env)
    h = bearer("sbmcp_app")
    client.post(f"/v1/app/approvals/{a['id']}", headers=h, json={"decision": "approve", "nonce": a["nonce"]})
    d = wait_status(client, a["id"], h)
    assert d["status"] == status and d["rc"] == reply[0] and frag in d["result"], d
    assert env["notify"].sent[-1]["payload"]["title"] == "Non riuscito: riavviare litellm"


def test_broker_timeout_is_unknown_outcome(client, fake, env):
    tokens(fake)
    env["ssh"].raise_exc = asyncio.TimeoutError()
    tool({"verbo": "restart", "argomento": "litellm"})
    a = last_request(env)
    h = bearer("sbmcp_app")
    client.post(f"/v1/app/approvals/{a['id']}", headers=h, json={"decision": "approve", "nonce": a["nonce"]})
    d = wait_status(client, a["id"], h)
    assert d["status"] == "failed" and "esito sconosciuto" in d["result"]


def test_key_removed_after_approval_executes_nothing(client, fake, env):
    tokens(fake)
    tool({"verbo": "restart", "argomento": "litellm"})
    a = last_request(env)
    # approvata, poi la chiave diventa illeggibile prima dell'esecuzione
    r = asyncio.run(_approve_then_break_key(a, env))
    assert r["status"] == "failed" and "chiave" in r["result"] and not env["ssh"].calls


async def _approve_then_break_key(a, env):
    approvals._write("UPDATE approvals SET status='approved' WHERE id=?", (a["id"],))
    os.chmod(env["key"], 0o644)
    try:
        return await approvals.execute(a["id"])
    finally:
        os.chmod(env["key"], 0o600)


def test_recover_after_restart_never_reexecutes(env):
    """B6: a request left `approved` by a restart (execution interrupted or
    never started) becomes `failed`, is not run again, and the owner hears."""
    tool({"verbo": "restart", "argomento": "llama-swap"})
    aid = last_request(env)["id"]
    approvals._write("UPDATE approvals SET status='approved', decided_at=? WHERE id=?", (time.time(), aid))
    assert asyncio.run(approvals.recover()) == 1
    row = approvals.get(aid)
    assert row["status"] == "failed" and "riavvio" in row["result"]
    assert env["ssh"].calls == []                       # never executed
    assert "Non riuscito" in env["notify"].sent[-1]["payload"]["title"]
    assert asyncio.run(approvals.recover()) == 0        # idempotent


def test_recover_old_request_is_only_recorded(env):
    tool({"verbo": "restart", "argomento": "llama-swap"})
    aid = last_request(env)["id"]
    approvals._write("UPDATE approvals SET status='approved', decided_at=? WHERE id=?",
                     (time.time() - 2 * approvals.SETTLE_WINDOW_S, aid))
    n = len(env["notify"].sent)
    assert asyncio.run(approvals.recover()) == 1
    assert approvals.get(aid)["status"] == "failed" and len(env["notify"].sent) == n


def test_execute_refuses_requests_not_approved(env):
    tool({"verbo": "restart", "argomento": "litellm"})
    a = last_request(env)
    r = asyncio.run(approvals.execute(a["id"]))      # ancora `pending`
    assert r["status"] == "pending" and not env["ssh"].calls


def test_outcome_lands_in_open_session(client, fake, env):
    tokens(fake)
    sess = orchestrator.get_session(ERIN, "s-ops")
    tool({"verbo": "restart", "argomento": "llama-swap"}, session=sess)
    a = last_request(env)
    h = bearer("sbmcp_app")
    client.post(f"/v1/app/approvals/{a['id']}", headers=h, json={"decision": "approve", "nonce": a["nonce"]})
    wait_status(client, a["id"], h)
    # Senza una conversazione persistita la ripresa non puo' avviare un turno:
    # l'esito resta comunque disponibile alla sessione che ha chiesto l'azione.
    assert sess.inbox and "Fatto: riavviato llama-swap" in sess.inbox[-1]


def test_outcome_continues_the_conversation_by_itself(client, fake, env):
    """Regression: autoresume called get_session(..., client="chat"), a
    TypeError swallowed by _outcome, so a chat never continued after an
    approval (it only got the _session_note fallback). The real path: a
    persisted conversation, an approval from it, the phone approves, and a
    detached turn answers in that conversation."""
    from assist import turns
    tokens(fake)
    h = bearer("sbmcp_app")
    fake.llm_reply("Chiedo l'approvazione.")
    d = client.post("/v1/assist", json={"text": "riavvia llama-swap", "client": "chat"}, headers=h).json()
    cid, sess = d["conversation_id"], orchestrator.SESSIONS[d["session_id"]]
    assert sess.conversation_id == cid
    tool({"verbo": "restart", "argomento": "llama-swap"}, session=sess,
         channel={"conversation_id": cid})
    a = last_request(env)
    fake.llm_reply("llama-swap è ripartito.")
    n = len(fake.llm_requests)
    client.post(f"/v1/app/approvals/{a['id']}", headers=h, json={"decision": "approve", "nonce": a["nonce"]})
    wait_status(client, a["id"], h)
    t0 = time.time()
    msgs = []
    while time.time() - t0 < 5:
        msgs = client.get(f"/v1/history/conversations/{cid}", headers=h).json()["messages"]
        if turns.running(cid) is None and msgs[-1]["role"] == "assistant" \
                and "ripartito" in (msgs[-1]["content"] or ""):
            break
        time.sleep(0.02)
    else:
        raise AssertionError(f"no automatic continuation: {msgs[-2:]}")
    # the model got the outcome as the prompt of a new turn ...
    sent = json.dumps(fake.llm_requests[n:], ensure_ascii=False)
    assert "[Esito dell'approvazione]" in sent and "riavviato llama-swap" in sent
    # harness review 2026-10-13 §4.2: the continuation is driven by server
    # output, so it only gets read-only tools (no read_url, no ops, no writes)
    from assist import egress
    cont = [r for r in fake.llm_requests[n:] if "[Esito dell'approvazione]" in json.dumps(r, ensure_ascii=False)]
    offered = {t["function"]["name"] for r in cont for t in r.get("tools") or []}
    assert cont and offered <= set(egress.AUTORESUME_TOOLS), offered
    # ... the turn finished cleanly, and the fallback note was not needed
    st = client.get(f"/v1/history/conversations/{cid}/turn", headers=h).json()
    assert st["status"] == "done", st
    assert not any("Aggiornamento:" in x for x in sess.inbox)


# ── firma: legata a tutti i campi e allineata al broker ─────────────────────

def test_hmac_binding():
    base = approvals.sign(KEY, "a" * 32, "restart", "llama-swap", 1800000000)
    assert re.fullmatch(r"[0-9a-f]{64}", base)
    for other in (approvals.sign(KEY, "b" * 32, "restart", "llama-swap", 1800000000),
                  approvals.sign(KEY, "a" * 32, "model-unload", "llama-swap", 1800000000),
                  approvals.sign(KEY, "a" * 32, "restart", "litellm", 1800000000),
                  approvals.sign(KEY, "a" * 32, "restart", "llama-swap", 1800000001),
                  approvals.sign(bytes(32), "a" * 32, "restart", "llama-swap", 1800000000)):
        assert other != base
    cmd = approvals.broker_command(KEY, "a" * 32, "restart", "llama-swap", now=1800000000)
    assert cmd == f"approvato {'a' * 32} {1800000000 + approvals.BROKER_TTL_S} " \
                  f"{approvals.sign(KEY, 'a' * 32, 'restart', 'llama-swap', 1800000060)} restart llama-swap"
    # ogni pezzo passa la lista bianca di forma del broker
    assert all(re.fullmatch(r"[A-Za-z0-9._-]+", t) and not t.startswith("-") for t in cmd.split(" "))


def test_message_and_verbs_match_the_broker_patch():
    """Se la patch cambia il messaggio firmato o l'elenco dei verbi, questo
    lo dice prima che in produzione ogni approvazione venga rifiutata."""
    src = PATCH.read_text(encoding="utf-8")
    assert '"v1|brain-assist|$ap_id|$ap_verbo|$ap_arg|$ap_scad"' in src
    m = re.search(r'^\+APPROVABILI="([^"]+)"', src, re.M)
    assert m and m.group(1).split() == list(approvals.VERBS)
    m = re.search(r"^\+APPROVAZIONE_MAX_TTL=(\d+)", src, re.M)
    assert m and approvals.BROKER_TTL_S < int(m.group(1))
    # la chiave si sovrascrive con una variabile; il default e' un segnaposto
    assert re.search(r'^\+APPROVAZIONE_KEY_FILE="\$\{HERMES_OPS_APPROVAL_KEY:-/srv/appdata/', src, re.M)


def test_broker_patches_are_host_neutral():
    """Le patch di esempio del broker (docs/examples/ops-broker):
    percorsi predefiniti come segnaposto (/srv/appdata), nessun percorso
    dell'host di chi le ha scritte."""
    for f in sorted(PATCH.parent.iterdir()):
        if not f.name.startswith("hermes-ops"):
            continue
        src = f.read_text(encoding="utf-8")
        assert not re.search(r"/mnt/(user|cache|disk\d+)/|/boot/con[f]ig", src), f.name
        if f.suffix == ".patch":
            assert src.startswith("Patch di riferimento"), f.name


# ── notifica vera: il nonce va nel push, MAI nell'archivio ──────────────────

def test_real_push_carries_nonce_but_inbox_does_not(fake, env, tmp_path, monkeypatch):
    monkeypatch.setattr(notify, "notify", _REAL_NOTIFY)
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_INBOX_STORE", str(tmp_path / "inbox.sqlite"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("PUSH_ENCRYPT", "0")
    push.reset()
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "erin", "device_id": "pixel9", "instance": "", "endpoint":
         "https://ntfy.example.com/upErin1?up=1", "updated": 1, "created": 1, "failures": 0}]}))
    seen = []
    fake.routes["POST ntfy.example.com/upErin1"] = lambda req: (seen.append(req), httpx.Response(200))[1]
    text, _ = tool({"verbo": "restart", "argomento": "llama-swap"})
    assert "sent to Erin's phone" in text
    body = json.loads(seen[0].content)
    assert body["type"] == "approval" and re.fullmatch(r"[0-9a-f]{32}", body["approval"]["nonce"])
    nonce = body["approval"]["nonce"]
    with sqlite3.connect(tmp_path / "inbox.sqlite") as c:
        rows = c.execute("SELECT * FROM notifications").fetchall()
    assert rows and all(nonce not in json.dumps(list(r)) for r in rows)
    push.reset()


_REAL_NOTIFY = notify.notify


def test_external_push_cannot_forge_an_approval(client, fake, monkeypatch):
    """Un webhook esterno (rotte /v1/internal/push) non puo' far comparire una
    notifica `approval`: la categoria viene riportata a quella della rotta."""
    from assist import internal
    seen = []

    async def fake_notify(user_id, payload, channel=None, *, category=None, source=None, app=None):
        seen.append((category, payload))
        return notify.DeliveryResult(user_id=user_id, category=category, requested="push", delivered=True)
    monkeypatch.setattr(notify, "notify", fake_notify)
    monkeypatch.setenv("PUSH_ROUTE_SECRET_PUSH_ERIN", "s3gr3to")
    internal.reset_state()
    body = json.dumps({"message": "riavvio?", "category": "approval",
                       "approval": {"id": "a" * 32, "nonce": "b" * 32}}).encode()
    sig = hmac.new(b"s3gr3to", body, hashlib.sha256).hexdigest()
    r = client.post("/v1/internal/push/push-erin", content=body,
                    headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"})
    assert r.status_code == 200, r.text
    assert seen[0][0] == "job" and "approval" not in seen[0][1]
