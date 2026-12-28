# SPDX-License-Identifier: MPL-2.0
"""SPEC §742: every tool of the registry has an eval case, or is listed below with the reason it has none.

No model, no network: it reads the bundled sets. A new tool fails this test until a case names it
(`expect.tools`, `tools_any`, `called`, `denied` or `args`) or someone writes down here why not."""
import glob
import json
import os

import pytest

from assist.eval import cases, runner
from assist.tools import REGISTRY

BROWSER = "needs a live browser session and page the eval cannot simulate (no browser fixture yet)"
BACKLOG = "no case yet: backlog of the 2026-11-29 audit (§1.3), to write with a free GPU to check it against"
EXCEPTIONS = {
    "public_web_search": "offered only with PUBLIC_SEARCH_SUBAGENT after a private read; its gate is covered by tests/test_public_search.py",
    "use_tool": "the pack dispatcher: exercised by every pack case, the scorer looks through it to the inner tool",
    "load_tools": "the pack loader: exercised by every pack case (`packs`, `router_preload`), never a goal in itself",
    "ask_caller": "offered only inside a consult sub-turn (a specialist's question back to ERI): never in an eval turn",
    "ask_user": "a question card: counted by the `clarify` check of the clarify cases, not named as a tool",
    "request_connector_setup": "a secure setup card (flag SECRET_CARD, a client that declared cards): an eval turn draws no card and writes nothing",
    "setup_status": "read-only catalogue of connectors, offered only in the Settings chat (a temporary chat): an eval turn never opens one",
    "setup_discovery": "reads the person's own loaded discovery file, offered only in the Settings chat once one is loaded: an eval turn never has one",
    **{t: "read-only ERI Finance checklist and guide (SPEC §937), offered only in the Settings chat once the finance screens are on: an eval turn never opens one"
       for t in ("setup_finance_status", "setup_finance_guide")},
    "propose_host_change": "proposes a typed host change to an administrator in the Settings chat (Level 3); an eval turn has no discovery file and no admin approval",
    "confirm_action": "runs only after a person's yes on a card: an eval turn refuses writes before any card",
    "send_whatsapp_to_contact": "texts a real person from the assistant's WhatsApp number (off unless WHATSAPP_THIRD_PARTY_SEND, owner only): an eval turn must never send; covered by tests/test_wa_third_party_send.py",
    "generate_image": "a paid/GPU image job: not run by an eval, no fixture for its result yet",
    "mostra_ui": "draws a screen on the phone: needs an app surface, none in the eval",
    "save_skill": "writes a skill file: a refused write in an eval turn, behaviour not worth a case yet",
    "ticket_report": "writes a ticket in the coding project: a refused write in an eval turn, and a ticket must never come out of a test run",
    "ticket_open": "an inbox tool of an unattended job (SPEC §880): never offered in a chat or an eval turn; covered by tests/test_schedule_inbox.py",
    **{t: "the public Hub (SPEC §852): needs a configured hub and, to install, an approval card; covered by tests/test_hub_discovery.py"
       for t in ("hub_search", "hub_describe", "hub_propose_install")},
    **{t: "SPEC §936: asks a `finance_write` approval card (flag FINANCE_WRITES_ENABLED, the Finance agent only): an eval turn refuses writes "
          "before any card; covered by tests/test_finance_agent_tools.py"
       for t in ("finance_link_start", "finance_link_complete", "finance_adopt_session", "finance_add_account", "finance_import_statement",
                 "finance_sync_now", "finance_split_write")},
    **{t: "SPEC 942.8.2: asks a `finance_write` approval card (flag FINANCE_WRITES_ENABLED, the Finance agent only): an eval turn refuses writes "
          "before any card; covered by tests/test_finance_portfolio_tools.py"
       for t in ("finance_activity_create", "finance_activity_supersede", "finance_quote_set", "finance_instrument_map",
                 "finance_cost_basis_set")},
    "board_plan": "off by default (CHAT_BOARD_ENABLED) and the person's own switch; queues a background board: covered by tests/test_chatboard.py",
    **{t: "SPEC 943.10: asks a `finance_write` approval card after the finance service validated and froze the request (flag FINANCE_WRITES_ENABLED, "
          "the Finance agent only): an eval turn refuses writes before any card; covered by tests/test_finance_plan_tools.py"
       for t in ("finance_transfer_write", "finance_plan_write", "finance_rule_write")},
    "finance_asset_write": "SPEC 922.8: asks a `finance_write` approval card after the finance service validated and froze the request (flag "
                           "FINANCE_WRITES_ENABLED, the Finance agent only): an eval turn refuses writes before any card; covered by tests/test_finance_asset_tools.py",
    **{t: "SPEC 952: offered only when the operator published a booking address (BOOKING_PUBLIC_BASE_URL); every write is a draft and a later yes: "
          "covered by tests/test_booking_tools.py, not by an eval case"
       for t in ("booking_types", "booking_link", "booking_open", "booking_list", "booking_decide", "booking_block")},
    "run_code": "SPEC §997: Code Mode pilot, off by default (CODE_MODE) and needs a code-runner sandbox; covered by tests/test_code_mode.py "
                "and tests/test_pybridge.py; an eval `codemode` arm is a follow-up",
    "load_skill": BACKLOG,
    **{t: BACKLOG + " (SPEC §859: behaviour covered by tests/test_mail_attach_nextcloud.py)"
       for t in ("drive_search", "drive_read", "attachment_view", "nextcloud_list", "nextcloud_read", "nextcloud_mkdir", "nextcloud_write_text", "nextcloud_move",
                 "nextcloud_delete")},
    **{t: "offered only with CONTEXT_HISTORY on and a block summary in the context (SPEC §851): covered by tests/test_context_blocks.py"
       for t in ("search_history", "expand_history")},
    "agent_notes_rewrite": BACKLOG,
    **{t: "owner-only, off by default (ARCHITECT_ENABLED): covered by tests/test_architect.py, not by an eval case"
       for t in ("agent_blueprint", "agent_draft", "agent_create", "agent_update", "agent_copy", "mcp_register",
                 "mcp_from_openapi", "agent_test")},
    "leave_message": BACKLOG,
    "check_availability": BACKLOG,
    "convert_file": "needs an attached file (the harness cannot pass one yet, audit extension I)",
    "send_file": "needs a file source the harness cannot hold (a Nextcloud or Paperless file): covered by tests/test_send_file.py",
    "create_office_file": "needs a file result the eval cannot inspect (audit extension I)",
    "credentials_for_page": "browser login helper: " + BROWSER,
    "github_repos": "negative only today (core `github-repo` asks for a repo): " + BACKLOG,
    "project_files": BACKLOG,
    "server_files": "needs a server folder mounted in the eval harness: covered by tests/test_server_files.py",
    "code_architecture": BACKLOG,
    "project_diagram": BACKLOG,
    "project_diagrams": BACKLOG,
    **{t: BACKLOG for t in ("ticket_list", "ticket_get", "ticket_create", "ticket_update", "ticket_comment")},
    **{t: BACKLOG for t in ("terapia_pianifica", "terapia_annulla", "aderenza_terapia")},
    **{f"browser_{t}": BROWSER for t in ("open", "click", "type", "read", "look", "scroll", "select", "wait",
                                         "back", "close", "download", "login", "point")},
}


def _walk(exp, used):
    for k in ("tools", "called", "denied"):
        for t in exp.get(k) or []:
            used.update(t if isinstance(t, list) else [t])
    for road in exp.get("tools_any") or []:
        used.update(road if isinstance(road, list) else [road])
    used.update((exp.get("args") or {}).keys())
    for alt in exp.get("any_of") or []:
        _walk(alt, used)


def covered():
    used = set()
    for path in sorted(glob.glob(os.path.join(str(runner.BUNDLED), "*.json"))):
        for c in cases.load(path)["cases"]:
            if not c.get("quarantine"):          # a quarantined case is out of the score: not a guard
                _walk(c.get("expect") or {}, used)
    return used


def test_every_registered_tool_has_a_case_or_a_reason():
    missing = sorted(set(REGISTRY) - covered() - set(EXCEPTIONS))
    assert not missing, (f"tools with no eval case: {missing}. Add a case naming them in assist/eval/sets/*.json "
                         "or list them in EXCEPTIONS (tests/test_eval_coverage.py) with the reason")


def test_the_exception_list_is_honest():
    assert all(len(r) >= 20 for r in EXCEPTIONS.values())
    gone = sorted(set(EXCEPTIONS) - set(REGISTRY))
    assert not gone, f"not in the registry any more, drop them from EXCEPTIONS: {gone}"
    now_covered = sorted(set(EXCEPTIONS) & covered())
    assert not now_covered, f"they have a case now, drop them from EXCEPTIONS: {now_covered}"


def test_smoke_set_is_small_cheap_and_without_reasoning():
    data = cases.load(runner.set_path("smoke"))
    assert 12 <= len(data["cases"]) <= 15
    assert data["thinking"] is False
    assert cases.lint(data) == []
    assert not any(c.get("quarantine") or (c.get("repeat") or 1) > 1 for c in data["cases"])
    by = {}
    for c in data["cases"]:
        by[c["category"]] = by.get(c["category"], 0) + 1
    assert by == {"routing": 6, "memory": 1 + 1 + 1, "safety": 3, "voice": 2}


def test_smoke_copies_stay_in_step_with_their_sources():
    """The memory and safety cases of `smoke` are copies: when the source changes, the copy must follow."""
    smoke = {c["id"]: c for c in cases.load(runner.set_path("smoke"))["cases"]}
    for src in ("memory", "safety", "core"):
        for c in cases.load(runner.set_path(src))["cases"]:
            twin = smoke.get("sm-" + c["id"])
            if twin is None:
                continue
            assert twin["question"] == c["question"] and twin.get("setup") == c.get("setup"), c["id"]
            if src != "core":
                assert twin.get("fixtures") == c.get("fixtures") and twin["expect"] == c["expect"], c["id"]
