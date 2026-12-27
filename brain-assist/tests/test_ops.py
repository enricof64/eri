# SPDX-License-Identifier: MPL-2.0
"""P9 ops — `stato_server` in sola lettura via il broker hermes-ops.

Nessun SSH vero: `ops.RUNNER` e' sostituito da un finto che registra l'argv e
restituisce (rc, stdout, stderr) scelti dal test. Si prova: chi vede e chi
puo' usare lo strumento, l'elenco chiuso dei verbi, i tentativi di iniezione
(che non devono MAI arrivare al runner), la forma dell'argv, il troncamento e
la traduzione dei codici d'uscita del broker."""
import asyncio
import json
import os

import pytest

from assist import orchestrator
from assist.auth import Principal
from assist.channels import identity
from assist.router import route
from assist.tools import CANONICAL, REGISTRY, ToolContext, visible
from assist.tools import ops

from conftest import bearer

ERIN = Principal("erin", ("erin", "family"), "app-erin", "erin+family")
CLEO = Principal("cleo", ("cleo", "family"), "app-cleo", "cleo+family")
FAMILY = Principal("family", ("family",), "wa-famiglia", "family")
ALL = Principal("erin", ("erin", "cleo", "family"), "master", "all", unrestricted=True)
SECRETARY = identity.secretary_principal(identity.ChannelsConf())


class FakeSSH:
    def __init__(self):
        self.calls = []
        self.reply = (0, b"ok\n", b"")
        self.raise_exc = None

    async def __call__(self, argv, timeout):
        self.calls.append((list(argv), timeout))
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.reply


@pytest.fixture
def ssh(monkeypatch):
    f = FakeSSH()
    monkeypatch.setattr(ops, "RUNNER", f)
    monkeypatch.delenv("OPS_TOKENS", raising=False)
    monkeypatch.delenv("OPS_OWNERS", raising=False)
    monkeypatch.setenv("OPS_SSH_KEY", "/config/ssh/eri-ops")
    monkeypatch.setenv("OPS_SSH_KNOWN_HOSTS", "/config/ssh/known_hosts")
    monkeypatch.setenv("OPS_SSH_TARGET", "root@192.168.0.10")
    had = ops.TOOL_NAME in REGISTRY
    ops.register_all()
    yield f
    if not had:
        REGISTRY.pop(ops.TOOL_NAME, None)


def run(args, p=ERIN, channel=None):
    ctx = ToolContext(principal=p, channel=dict(channel or {}))
    return asyncio.run(ops._stato_server(ctx, args))


# ── registrazione e visibilita' ─────────────────────────────────────────────

def test_not_registered_without_key():
    # conftest: OPS_SSH_KEY punta a un file inesistente -> niente nel prompt
    assert ops.TOOL_NAME not in REGISTRY
    assert not ops.configured()


def test_in_canonical_last_so_prefix_changes_once():
    # in coda al momento dell'aggiunta (dopo location); gli strumenti arrivati
    # dopo (Condividi con ERI) si accodano a loro volta, senza spostarlo
    assert CANONICAL.index("stato_server") == CANONICAL.index("location") + 1
    from assist.tools.agenda import AGENDA_TOOL_NAMES
    tail = (["paperless_upload", "nextcloud_upload", "nextcloud_list", "nextcloud_read", "nextcloud_mkdir", "nextcloud_write_text", "nextcloud_move", "nextcloud_delete", "mail_save_attachments", "mail_read_attachment", "drive_search", "drive_read", "attachment_view", "share_stage", "share_create", "share_list", "share_revoke", "azione_server"] + AGENDA_TOOL_NAMES
            + ["booking_types", "booking_link", "booking_open", "booking_list", "booking_decide", "booking_block"]   # ERI Booking (SPEC 952)
            + ["nearby_places", "load_skill", "whatsapp_trust", "cerca_wiki", "leggi_wiki",
               "percorso", "isocrona", "piano_lavoro", "github_repo",
               "elenca_documenti", "conta_documenti", "estrai_da_documenti",
               "save_skill",  # procedural memory (SPEC §159)
               "python",
               "leggi_documento",  # reading inside one document (SPEC §163)
               "camera_privacy",  # camera privacy mode (SPEC §187)
               "generate_image",  # picture generation (SPEC §711)
               "hub_search", "hub_describe", "hub_propose_install",  # the public Hub (SPEC §852)
               "server_files",  # server folders without a project link
               "send_whatsapp_to_contact"])  # WhatsApp to another person, off by default
    # ERI Agenda (SPEC §35), nearby_places (§40), load_skill (§42), whatsapp_trust (2026-10-22)
    # offline knowledge (Kiwix), offline routing (Valhalla), document listing/count (RAG)
    assert CANONICAL[-len(tail):] == tail


def test_only_owner_sees_it(ssh):
    names = ["ask_brain", "stato_server"]
    assert visible(names, ERIN) == names
    for p in (CLEO, FAMILY, SECRETARY, ALL, None):
        assert visible(names, p) == ["ask_brain"], p


def test_ops_tokens_allowlist(ssh, monkeypatch):
    monkeypatch.setenv("OPS_TOKENS", "app-erin,wa-erin")
    assert ops.allowed(ERIN)
    other_erin_key = Principal("erin", ("erin", "family"), "openai-script", "erin+family")
    assert not ops.allowed(other_erin_key)
    # un token `all` passa SOLO se nominato
    assert not ops.allowed(ALL)
    monkeypatch.setenv("OPS_TOKENS", "master")
    assert ops.allowed(ALL)
    # ...ma il nome del token non basta se l'utente non e' il proprietario
    monkeypatch.setenv("OPS_TOKENS", "app-cleo")
    assert not ops.allowed(CLEO)


def test_handler_refuses_other_roles_even_with_owner_principal(ssh):
    for p, ch in ((CLEO, {}), (FAMILY, {}), (SECRETARY, {}), (ALL, {}),
                  (ERIN, {"role": "partner"}), (ERIN, {"role": "couple_group"}),
                  (ERIN, {"role": "secretary"})):
        assert run({"verbo": "gpu"}, p, ch) == ops.DENIED, (p, ch)
    assert ssh.calls == []
    run({"verbo": "gpu"}, ERIN, {"role": "owner"})
    assert len(ssh.calls) == 1


def test_not_in_couple_or_secretary_profiles():
    assert "stato_server" not in identity.COUPLE_TOOLS
    assert "stato_server" not in identity.SECRETARY_TOOLS
    assert "stato_server" not in identity.SECRETARY_TOOLS_AVAIL


# ── elenco chiuso dei verbi ─────────────────────────────────────────────────

BROKER_READ = {"help", "status", "containers", "container-logs", "logs", "disk-status",
               "restic-status", "checks", "gpu", "resources", "models", "versions", "health",
               "ports", "cron-list", "compose-list", "compose-show", "read-script"}


def test_enum_is_exactly_the_read_only_verbs(ssh):
    enum = REGISTRY["stato_server"].parameters["properties"]["verbo"]["enum"]
    assert set(enum) == BROKER_READ == set(ops.VERBS)
    assert not set(enum) & set(ops.WRITE_VERBS)
    assert "pi-list" not in enum


@pytest.mark.parametrize("verb", sorted(ops.WRITE_VERBS) + ["pi-list", "bash", "rm", "", "HELP",
                                                            "help ", "status;id"])
def test_write_and_unknown_verbs_never_reach_ssh(ssh, verb):
    out = run({"verbo": verb, "argomento": "llama-swap"})
    assert out.startswith("stato_server:")
    assert ssh.calls == []


def test_write_verb_message_says_read_only(ssh):
    out = run({"verbo": "restart", "argomento": "llama-swap"})
    assert "read-only" in out


@pytest.mark.parametrize("args,expected", [
    ({"verbo": "gpu"}, "gpu"),
    ({"verbo": "containers"}, "containers"),
    ({"verbo": "checks"}, "checks"),
    ({"verbo": "status", "argomento": "llama-swap"}, "status llama-swap"),
    ({"verbo": "container-logs", "argomento": "eri-brain-api"}, "container-logs eri-brain-api 40"),
    ({"verbo": "container-logs", "argomento": "eri-brain-api", "righe": 10}, "container-logs eri-brain-api 10"),
    ({"verbo": "container-logs", "argomento": "eri-brain-api", "righe": 99999}, "container-logs eri-brain-api 200"),
    ({"verbo": "container-logs", "argomento": "eri-brain-api", "righe": 0}, "container-logs eri-brain-api 1"),
    ({"verbo": "logs", "argomento": "restic"}, "logs restic 60"),
    ({"verbo": "logs", "argomento": "syslog", "righe": "20"}, "logs syslog 20"),
    ({"verbo": "health", "argomento": "litellm"}, "health litellm"),
    ({"verbo": "read-script", "argomento": "backup-hetzner"}, "read-script backup-hetzner"),
    ({"verbo": "compose-show", "argomento": "second_brain"}, "compose-show second_brain"),
    ({"verbo": "compose-show", "argomento": "immich.v2"}, "compose-show immich.v2"),
])
def test_valid_commands(ssh, args, expected):
    run(args)
    assert len(ssh.calls) == 1
    argv = ssh.calls[0][0]
    assert argv[-1] == expected


INJECTIONS = [
    "llama-swap; rm -rf /", "llama-swap && id", "$(id)", "`id`", "llama-swap\nid",
    "llama-swap\rid", "../../etc/shadow", "/etc/shadow", "--help", "-f", "llama swap",
    "llama-swap|cat", "llama-swap>x", "*", "@", "llama-swap\x00", "nginx", "LLAMA-SWAP",
]


@pytest.mark.parametrize("bad", INJECTIONS)
@pytest.mark.parametrize("verb", ["status", "container-logs", "logs", "health", "read-script"])
def test_injection_in_choice_args_never_reaches_ssh(ssh, verb, bad):
    out = run({"verbo": verb, "argomento": bad})
    assert out.startswith("stato_server:")
    assert ssh.calls == []


@pytest.mark.parametrize("bad", ["..", ".", "../x", "x/y", "-rf", "x;y", "x\ny", "$(id)", "a b",
                                 "x" * 65, "", "progetto`id`"])
def test_injection_in_compose_project_never_reaches_ssh(ssh, bad):
    out = run({"verbo": "compose-show", "argomento": bad})
    assert out.startswith("stato_server:")
    assert ssh.calls == []


@pytest.mark.parametrize("bad", ["5; id", "abc", "1e3", "$(id)", [1], {"a": 1}])
def test_bad_line_counts_refused(ssh, bad):
    out = run({"verbo": "logs", "argomento": "syslog", "righe": bad})
    assert out.startswith("stato_server:")
    assert ssh.calls == []


def test_negative_lines_clamped_not_passed_as_option(ssh):
    run({"verbo": "logs", "argomento": "syslog", "righe": -5})
    assert ssh.calls[0][0][-1] == "logs syslog 1"


def test_arg_where_none_expected_and_missing_arg(ssh):
    assert "takes no argument" in run({"verbo": "gpu", "argomento": "x"})
    assert "needs the argument" in run({"verbo": "status"})
    assert "does not take righe" in run({"verbo": "gpu", "righe": 5})
    assert ssh.calls == []


# ── forma della chiamata SSH ────────────────────────────────────────────────

def test_argv_shape(ssh):
    run({"verbo": "status", "argomento": "llama-swap"})
    argv, timeout = ssh.calls[0]
    assert argv[0] == "ssh"
    assert argv[argv.index("-i") + 1] == "/config/ssh/eri-ops"
    assert argv[argv.index("-F") + 1] == "/dev/null"
    for o in ("BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes",
              "UserKnownHostsFile=/config/ssh/known_hosts"):
        assert o in argv
    # destinazione dopo '--', comando come UN solo elemento finale
    assert argv[-3:] == ["--", "root@192.168.0.10", "status llama-swap"]
    assert timeout == ops.TIMEOUT_S


def test_real_runner_uses_exec_not_shell(monkeypatch):
    seen = {}

    class P:
        returncode = 0

        async def communicate(self):
            return b"x", b""

    async def fake_exec(*argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return P()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    rc, out, err = asyncio.run(ops._ssh_runner(["ssh", "--", "h", "gpu"], 5))
    assert rc == 0 and seen["argv"] == ("ssh", "--", "h", "gpu")
    assert "shell" not in seen["kw"]


# ── output e codici del broker ──────────────────────────────────────────────

def test_ok_output_with_header(ssh):
    ssh.reply = (0, b"GPU0 12000 MiB\nGPU1 4000 MiB\n", b"")
    out = run({"verbo": "gpu"})
    assert out.startswith("stato_server «gpu»:") and "GPU1 4000 MiB" in out


def test_control_chars_and_ansi_stripped(ssh):
    ssh.reply = (0, b"\x1b[31mrosso\x1b[0m\x07 ok\x00", b"")
    out = run({"verbo": "containers"})
    assert "\x1b" not in out and "\x07" not in out and "\x00" not in out and "rosso ok" in out


def test_logs_truncated_keeping_most_recent_lines(ssh):
    lines = "\n".join(f"riga {i:05d} " + "x" * 60 for i in range(2000))
    ssh.reply = (0, lines.encode(), b"")
    out = run({"verbo": "logs", "argomento": "syslog", "righe": 300})
    assert len(out) <= ops.MAX_OUT + 100
    assert "riga 01999" in out and "riga 00000" not in out and "truncated: last" in out


def test_other_verbs_truncated_keeping_head(ssh):
    lines = "\n".join(f"container-{i:04d} Up 3 days" for i in range(1000))
    ssh.reply = (0, lines.encode(), b"")
    out = run({"verbo": "containers"})
    assert len(out) <= ops.MAX_OUT + 100
    assert "container-0000" in out and "container-0999" not in out and "truncated: first" in out


def test_one_huge_line_truncated(ssh):
    ssh.reply = (0, b"y" * 50000, b"")
    out = run({"verbo": "versions"})
    assert len(out) <= ops.MAX_OUT + 100


@pytest.mark.parametrize("rc,err,needle", [
    (64, b"hermes-ops: rifiutato (verbo non concesso al chiamante brain-assist: restart).",
     "refused by the broker"),
    (75, b"hermes-ops: ERRORE - audit non scrivibile.", "fail-closed"),
    (77, b"", "confirmation"),
    (70, b"", "FAILED"),
    (255, b"ssh: connect to host 192.168.0.10 port 22: Connection refused", "SSH"),
    (3, b"boh", "unexpected error"),
])
def test_broker_exit_codes_mapped(ssh, rc, err, needle):
    ssh.reply = (rc, b"", err)
    out = run({"verbo": "gpu"})
    assert needle in out


def test_timeout_and_missing_ssh(ssh):
    ssh.raise_exc = asyncio.TimeoutError()
    assert "timed out" in run({"verbo": "gpu"})
    ssh.raise_exc = FileNotFoundError("ssh")
    assert "SSH client not available" in run({"verbo": "gpu"})


def test_output_not_logged(ssh, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    ssh.reply = (0, b"SEGRETO-NELL-OUTPUT", b"")
    run({"verbo": "compose-show", "argomento": "second_brain"})
    assert "SEGRETO-NELL-OUTPUT" not in caplog.text
    assert "OPS compose-show second_brain rc=0" in caplog.text


# ── router e turni completi ─────────────────────────────────────────────────

def test_router_offers_it_for_server_questions(ssh):
    for q in ("Come sta il server?", "quanta VRAM usa la gpu?", "è andato il backup restic?",
              "mostrami i log di litellm", "stato dei container"):
        assert "ops" in route(q).groups, q
    assert "ops" not in route("che tempo fa domani?").groups


def test_owner_turn_offers_and_runs_it(client, fake, ssh):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"], name="app-erin")
    ssh.reply = (0, b"llama-swap Up 15 hours (healthy)", b"")
    fake.llm_reply("", [("stato_server", {"verbo": "status", "argomento": "llama-swap"})])
    fake.llm_reply("llama-swap è su da 15 ore.")
    d = client.post("/v1/assist", json={"text": "stato del container llama-swap"},
                    headers=bearer("sbmcp_e")).json()
    assert d["text"] == "llama-swap è su da 15 ore."
    names = [t["function"]["name"] for t in fake.llm_requests[0]["tools"]]
    assert "stato_server" in names
    assert [c[0][-1] for c in ssh.calls] == ["status llama-swap"]
    tool_msgs = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert any("Up 15 hours" in t for t in tool_msgs)


def test_partner_turn_neither_offered_nor_runnable(client, fake, ssh):
    fake.add_token("sbmcp_c", "cleo+family", ["cleo", "family"], name="app-cleo")
    fake.llm_reply("", [("stato_server", {"verbo": "gpu"})])
    fake.llm_reply("Non posso.")
    client.post("/v1/assist", json={"text": "come sta il server?"}, headers=bearer("sbmcp_c"))
    names = [t["function"]["name"] for t in fake.llm_requests[0].get("tools") or []]
    assert "stato_server" not in names
    assert ssh.calls == []
    tool_msgs = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert all("tool not available in this conversation" in t for t in tool_msgs)


def test_couple_group_and_secretary_turns_cannot_run_it(fake, ssh):
    for p, prof in ((FAMILY, identity.profile_for("couple_group")),
                    (SECRETARY, identity.profile_for("secretary"))):
        fake.llm_requests.clear()
        fake.llm_reply("", [("stato_server", {"verbo": "gpu"})])
        fake.llm_reply("No.")
        sess = orchestrator.get_session(p, None)
        asyncio.run(orchestrator.start_turn(p, sess, "come sta il server?",
                                            allowed_tools=prof.tools, prompt_variant=prof.variant,
                                            channel={"role": prof.role}))
        names = [t["function"]["name"] for t in fake.llm_requests[0].get("tools") or []]
        assert "stato_server" not in names
    assert ssh.calls == []


def test_openai_key_of_someone_else_does_not_get_it(client, fake, ssh):
    fake.add_token("sbmcp_x", "cleo", ["cleo"], name="openai-cleo")
    fake.llm_reply("ok")
    client.post("/v1/chat/completions", headers=bearer("sbmcp_x"), json={
        "model": "eri", "messages": [{"role": "user", "content": "stato del server"}]})
    sent = json.dumps(fake.llm_requests[0].get("tools") or [])
    assert "stato_server" not in sent


# SPEC §114: a service stopped by design is named as such, not as a fault
def test_stopped_by_design_service_is_annotated(ssh):
    ssh.reply = (0, b"hermes Exited (0) 3 weeks ago\nlitellm Up 3 days", b"")
    out = run({"verbo": "containers"})
    assert "hermes is stopped by design" in out
    ssh.reply = (0, b"exited", b"")
    assert "stopped by design" in run({"verbo": "status", "argomento": "hermes"})
    ssh.reply = (0, b"litellm Up 3 days", b"")
    assert "stopped by design" not in run({"verbo": "containers"})
    # the broker's own name is not the stopped service
    ssh.reply = (0, b"hermes-ops ok", b"")
    assert "stopped by design" not in run({"verbo": "logs", "argomento": "hermes-ops"})


# ── V2-M5: the whitelists are the install's, empty by default ────────────────

def _fresh_import(code: str, **env):
    """Run `code` in a fresh interpreter with the OPS_* lists unset (or as given)."""
    import subprocess
    import sys
    base = {k: v for k, v in os.environ.items() if not k.startswith("OPS_") or k in ("OPS_SSH_TARGET",)}
    base.update(env)
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    base["PYTHONPATH"] = os.pathsep.join([root, os.path.join(os.path.dirname(root), "packages")])
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=base,
                       cwd=os.path.dirname(here), timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    return r.stdout.strip()


def test_lists_are_empty_without_configuration_and_the_verbs_refuse():
    out = _fresh_import(
        "from assist.tools import ops\nfrom assist import approvals\n"
        "print(ops.CONTAINERS, ops.SCRIPT_KEYS, ops.LOG_KEYS, ops.HEALTH_KEYS, ops.STOPPED_BY_DESIGN,"
        " approvals.RESTARTABLE, approvals.MODELS)\n"
        "for a in ({'verbo':'status','argomento':'litellm'},{'verbo':'read-script','argomento':'backup-check'}):\n"
        "    try: ops.build_command(a); print('ACCEPTED')\n"
        "    except ops.OpsArgError as e: print('refused:', e)\n"
        "for v, a in (('restart','litellm'),('model-load','qwen38-27b'),('compose-up','shop')):\n"
        "    try: print(approvals.validate(v, a))\n"
        "    except approvals.ApprovalArgError as e: print('refused:', e)\n"
        "print(repr(ops.stopped_note('status hermes', 'hermes exited')))")
    lines = out.splitlines()
    assert lines[0] == "() () () () () () ()"
    assert lines[1].startswith("refused: 'status': no container") and lines[2].startswith("refused: 'read-script'")
    assert lines[3].startswith("refused: nessun container") and lines[4].startswith("refused: nessun modello")
    assert lines[5] == "('compose-up', 'shop')"          # a compose project is a free name the broker checks
    assert lines[6] == "''"


def test_lists_come_from_the_environment():
    out = _fresh_import(
        "from assist.tools import ops\nfrom assist import approvals\n"
        "print(ops.CONTAINERS, ops.STOPPED_BY_DESIGN, approvals.RESTARTABLE, approvals.MODELS)",
        OPS_CONTAINERS="a, b ,a", OPS_STOPPED_BY_DESIGN="b", OPS_RESTARTABLE="a", OPS_MODELS="m1,m2")
    assert out == "('a', 'b') ('b',) ('a',) ('m1', 'm2')"
