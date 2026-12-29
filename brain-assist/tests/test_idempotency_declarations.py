# SPDX-License-Identifier: MPL-2.0
"""SPEC §218: every tool declares how it behaves when a turn is re-sent.

This list IS the inventory. A new tool that is not in it, or one without an
`idempotency=` declaration, fails CI: add the tool to the right group below
(and give it `idempotency="key"|"natural"|"none"` in its `ServerTool`). Moving
a tool between groups is a decision to review, not a formality.
"""
import pytest

from assist import idempotency as idem
from assist.finance import cashflow_tools as finance_cashflow_tools, entity_tools as finance_entity_tools
from assist import orchestrator  # noqa: F401 — imports every tools module
from assist.tools import REGISTRY, drive, kiwix, mail, mail_attach, nextcloud, ops, ops_azione, share, valhalla

# "key": an effect OUTSIDE ERI (or a job / approval / reminder that fires one) that is harmful
# twice. The dispatcher claims a key before running the handler.
KEY = {
    "send_whatsapp_to_contact": "texts another person on WhatsApp (two-step: the draft is single-use and the send needs the next turn's yes)",
    "mail_send": "sends a mail (the assistant's own mailbox sends at once; the user's goes through a draft)",
    "calendar_add": "writes a calendar event (draft + confirm_id; the confirm call is single-use)",
    "booking_types": "creates, changes or removes a public booking type (draft + confirm_id; the confirm call is single-use)",
    "booking_link": "creates a public invite link (draft + confirm_id)",
    "booking_open": "opens an extra bookable window (draft + confirm_id)",
    "booking_decide": "approves, declines or cancels a booking, which may mail the visitor its fixed template (draft + confirm_id)",
    "booking_block": "holds or releases a time on the booking page (draft + confirm_id)",
    "task_add": "creates a task in the task service",
    "remember": "writes a memory",
    "wiki_create": "creates a wiki page (own wiki at once; shared/work wiki: draft + confirm_id)",
    "wiki_update": "edits a wiki page (draft + confirm_id; appending to own daily page is direct)",
    "project_create": "creates a project (draft + confirm_id; the confirm call is single-use)",
    "project_set_faces": "changes a project's faces and seeds its template (draft + confirm_id)",
    "project_move_chat": "files this chat in a project (draft + confirm_id)",
    "project_link": "links a resource to a project (draft + confirm_id)",
    "project_link_folder": "links an ERI Files folder into a project's Files folder (draft + confirm_id; a link, nothing moved)",
    "journal_note": "writes a journal entry",
    "paperless_upload": "uploads a document to Paperless",
    "nextcloud_upload": "uploads a file to Nextcloud",
    "mail_save_attachments": "saves scanned mail attachments to Nextcloud (dry run + confirm_id; idempotent by name and size)",
    "nextcloud_mkdir": "creates a Nextcloud folder (draft + confirm_id)",
    "nextcloud_write_text": "writes a text file to Nextcloud (draft + confirm_id; never overwrites unless confirmed)",
    "nextcloud_move": "moves or renames a Nextcloud file (draft + confirm_id; never replaces)",
    "nextcloud_delete": "deletes a Nextcloud file or folder into the trash bin (draft + confirm_id)",
    "share_create": "creates a public share link (single-use draft + confirm_id, after share_stage's preview)",
    "share_revoke": "deletes a share link (draft + confirm_id)",
    "timer": "starts an in-chat timer (and the phone's clock timer): only action=start is guarded",
    "follow_up": "schedules a later run of ERI in the chat",
    "delegate_task": "starts a background job",
    "piano_lavoro": "starts a long multi-step job",
    "board_plan": "starts a chat board (several consults and a synthesis)",
    "deep_research": "starts a Deep Research job",
    "code_task": "asks the phone's approval to start an ERI Code session",
    "leave_message": "notifies the owner (WhatsApp secretary)",
    "terapia_pianifica": "plans reminders, calendar events and a task (draft + confirm_id)",
    "ticket_create": "creates a work-space ticket (draft + confirm_id)",
    "ticket_comment": "comments a work-space ticket (draft + confirm_id)",
    "ticket_report": "opens a ticket for the coding side from any agent (rate-limited, deduped by title, nothing starts)",
    "ticket_open": "an unattended job opens a ticket for an agent to investigate (SPEC §880: per-run and daily caps, an open title gets a comment)",
    "azione_server": "asks the owner's approval of a server action",
    "agent_create": "opens an approval card to create an agent (ERI Architect, SPEC §811)",
    "agent_update": "opens an approval card to change or enable an agent (ERI Architect)",
    "agent_copy": "opens an approval card to copy an agent so it can be customised (ERI Architect, SPEC §814)",
    "mcp_register": "opens an approval card to register a tool server (ERI Architect)",
    "mcp_from_openapi": "opens an approval card to register an OpenAPI allowlist (ERI Architect)",
    "save_skill": "saves a procedure as a skill",
    "home_control": "Home Assistant: only action=toggle is guarded (on/off/set are idempotent)",
    "generate_image": "spends GPU time or money on a picture (a paid alias: only the confirm_id call is guarded)",
}
# "natural": read-only, or doing it again leaves the same state.
NATURAL = {
    "booking_list", "aderenza_terapia", "agent_blueprint", "agent_draft", "agent_notes_rewrite", "agent_test", "agenda_brief", "artifact", "ask_brain", "ask_user", "background_task_status", "request_connector_setup", "setup_status", "setup_discovery", "propose_host_change", "setup_finance_status", "setup_finance_guide",
    "browser_back", "browser_close", "browser_download", "browser_look", "browser_open", "browser_read",
    "browser_scroll", "browser_wait", "calendar_free", "calendar_list", "calendar_move", "camera_look",
    "ask_caller", "camera_privacy", "cerca_wiki", "check_availability", "code_architecture", "consult_agent",
    "conta_documenti", "contact_info", "convert_file", "create_office_file", "send_file", "elenca_documenti", "estrai_da_documenti",
    "github_issue", "github_issues", "github_repo", "github_repos", "home_state", "isocrona",
    "leggi_documento", "leggi_wiki", "load_skill", "load_tools", "location", "mail_accounts", "nextcloud_list", "nextcloud_read", "drive_search", "drive_read", "attachment_view", "share_stage", "share_list", "search_history", "expand_history",
    "mail_read", "mail_read_attachment", "mail_search", "mail_show", "mail_triage", "mostra_ui", "nearby_places", "percorso",
    "project_diagram", "project_diagrams", "project_files", "server_files", "python", "run_code", "read_url", "research_status",
    "stato_server", "project_list", "wiki_search", "wiki_read", "wiki_list", "wiki_link_suggest", "task_list", "task_update", "terapia_annulla", "ticket_get", "ticket_list",
    "ticket_update", "weather", "web_search", "public_web_search", "whatsapp_trust",
    "hub_search", "hub_describe", "hub_propose_install",   # SPEC §852: a proposal only shows a card (duplicates refused)
    # SPEC §936: each only validates and shows a `finance_write` card; an identical pending card is refused as a duplicate and a refused one
    # is not asked again for 30 minutes. The effect runs once, on the person's approval.
    "finance_link_start", "finance_link_complete", "finance_adopt_session", "finance_add_account", "finance_import_statement",
    "finance_sync_now", "finance_split_write",
    "finance_activity_create", "finance_activity_supersede", "finance_quote_set", "finance_instrument_map", "finance_cost_basis_set",
    "finance_transfer_write", "finance_plan_write", "finance_rule_write", "finance_asset_write", "finance_entity_write", "finance_cashflow_write",
    "cashflow_spendable", "cashflow_forecast", "cashflow_upcoming", "cashflow_reserves", "cashflow_year", "cashflow_regularity", "cashflow_allocation",
    "cashflow_alerts",
}
# "none": deliberately not guarded here, another mechanism owns it.
NONE = {
    "use_tool": "wrapper: the inner tool is dispatched (and guarded) under its own name",
    "confirm_action": "wrapper (temporary chat): the held draft is dispatched through _exec_tool and guarded under its own name",
    "browser_click": "a page is a state machine ERI drives; consequential steps are phone approvals (SPEC §157)",
    "browser_type": "same",
    "browser_select": "same",
    "browser_login": "the person logs in themselves in the live view",
    "credentials_for_page": "a phone approval per call, single-use request (SPEC §232)",
    "browser_point": "a visual click: the same state machine as browser_click (SPEC §223)",
}


@pytest.fixture(scope="module", autouse=True)
def _all_tools_registered():
    """Tools that register only when configured: register them for the check."""
    before = dict(REGISTRY)
    mail.register_all()
    mail_attach.register_all()
    share.register_all()
    assert nextcloud.TOOLS and drive.TOOLS and share.TOOLS
    ops.register_all()
    ops_azione.register_all()
    finance_entity_tools.register_all()               # SPEC 926.4: registered only with FINANCE_ENTITIES_ENABLED
    finance_cashflow_tools.register_all()             # CF12: registered only with FINANCE_CASHFLOW_AGENT_ENABLED
    for t in (kiwix.CERCA, kiwix.LEGGI, valhalla.PERCORSO, valhalla.ISOCRONA):
        REGISTRY.setdefault(t.name, t)
    yield
    REGISTRY.clear()                  # leave the registry as other tests expect it
    REGISTRY.update(before)


def test_every_registered_tool_declares_its_idempotency():
    undeclared = sorted(n for n, t in REGISTRY.items() if t.idempotency not in idem.DECLARATIONS)
    assert not undeclared, (f"{undeclared}: add `idempotency=\"key\"|\"natural\"|\"none\"` to the ServerTool "
                            "(SPEC §218; see docs/dev/brain-assist-tools-and-agents.md) and list it in "
                            "tests/test_idempotency_declarations.py")


def test_the_declaration_list_is_exactly_the_registry():
    listed = set(KEY) | NATURAL | set(NONE)
    assert not (set(KEY) & NATURAL or set(KEY) & set(NONE) or NATURAL & set(NONE)), "a tool in two groups"
    assert sorted(set(REGISTRY) - listed) == [], "tool(s) registered but not in the declaration list"
    assert sorted(listed - set(REGISTRY)) == [], "tool(s) in the list but no longer registered"


@pytest.mark.parametrize("group,expected", [(KEY, "key"), (NATURAL, "natural"), (NONE, "none")])
def test_each_tool_is_declared_as_the_list_says(group, expected):
    wrong = {n: REGISTRY[n].idempotency for n in group if n in REGISTRY and REGISTRY[n].idempotency != expected}
    assert not wrong, wrong


def test_two_step_tools_guard_only_the_call_that_is_not_the_confirmation():
    for n in ("mail_send", "calendar_add", "paperless_upload", "nextcloud_upload", "terapia_pianifica",
              "ticket_create", "ticket_comment"):
        assert REGISTRY[n].idem_when is idem.unconfirmed, n
        assert not REGISTRY[n].idem_when({"confirm_id": "d1"}) and REGISTRY[n].idem_when({})


def test_key_tools_name_what_identifies_the_effect_where_the_body_is_worded_by_the_model():
    assert REGISTRY["mail_send"].idem_fields == ("account", "to", "cc", "reply_all", "subject", "reply_to_id", "attachments")
    assert "body" not in REGISTRY["mail_send"].idem_fields
    assert REGISTRY["home_control"].idem_when({"action": "toggle"})
    assert not REGISTRY["home_control"].idem_when({"action": "turn_on"})
    assert REGISTRY["timer"].idem_when({"action": "start"}) and not REGISTRY["timer"].idem_when({"action": "list"})


def test_mcp_tools_are_guarded_unless_the_server_says_read_only_or_idempotent():
    from assist.mcp_client import registry
    srv = {"id": "s1", "name": "Notes", "slug": "notes", "kind": "mcp", "timeout_s": 10}

    def tool(ann, risk="write"):
        return registry._server_tool(srv, {"name": "do", "exposed_name": "mcp__notes__do", "description": "d",
                                           "input_schema": {"type": "object"}, "needs_approval": False,
                                           "annotations": ann, "risk": risk})
    assert tool({}).idempotency == "key"
    assert tool({"readOnlyHint": True}, "read").idempotency == "natural"
    assert tool({"idempotentHint": True}).idempotency == "natural"
    assert tool({"readOnlyHint": True}, "write").idempotency == "key"      # the owner's risk override wins


def test_every_phone_tool_the_server_can_name_is_classified():
    from assist.agents.service import DEVICE_TOOLS
    missing = [n for n in list(DEVICE_TOOLS) + ["current_location"] if n not in idem.DEVICE]
    assert not missing, f"phone tools without a class in idempotency.DEVICE: {missing}"


def test_mail_send_remembers_a_send_that_may_have_gone_out_and_releases_a_refusal():
    ok = REGISTRY["mail_send"].idem_ok
    assert ok("Sent from a@example.org to b@example.org — «Hi».")
    assert ok("Sending NOT confirmed from a@example.org (smtp timeout). It may have gone out anyway: do not retry")
    assert not ok("Not sent: mail goes out only when the user explicitly asks for it in this message.")
    assert not ok("Missing recipient (to).")
