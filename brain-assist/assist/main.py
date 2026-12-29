# SPDX-License-Identifier: MPL-2.0
"""App FastAPI di brain-assist: /health, /v1/me, /v1/assist*, /v1/app/*, WS."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, attachments, bodylimit, http, llm, orchestrator, prompt, ratelimit, secure_defaults, vision
from .auth import Principal, require_principal
from .errors import ApiError, body
from .gateway import router as app_router
from .spaces_gateway import router as app_spaces_router
from .work_hub import router as work_hub_router
from .code_maps import internal as code_maps_internal
from .code_maps import router as code_maps_router
from .work_status import router as work_status_router
from .work_budget import router as work_budget_router
from .routines import router as routines_router
from .tickets.eri_work import router as eri_work_router
from .tickets.agent_gateway import router as agent_gateway_router
from .tickets.sync.routes import router as ticket_sync_router
from .project_move import router as project_move_router
from .work_merge import router as work_merge_router
from .push import router as push_router
from .tools.image_gen import router as image_gen_router
from .tickets import report as _ticket_report  # noqa: F401  SPEC §872 tool registers here, not in tools/__init__, to keep the import-cycle ratchet
from .tickets import inbox as _ticket_open  # noqa: F401  SPEC §880 `ticket_open` registers here too, same reason
from .tools import attachment_view as _attachment_view, drive as _drive, mail_attach as _mail_attach, nextcloud as _nextcloud  # noqa: F401  SPEC §859 tools register here, not in tools/__init__, to keep the import-cycle ratchet
from .tools import share as _share  # noqa: F401  SPEC §861 share-link tools, same reason
from .hub import tools as _hub_tools  # noqa: F401  registers hub_search/describe/propose_install (SPEC §852); here, not in tools/, to keep the import-cycle ratchet
from .webpush import router as webpush_router
from .apns import router as apns_router
from .app_routes_brain import router as app_brain_router
from .app_routes_services import router as app_services_router
from .integrations import router as integrations_router
from .messaging import router as messaging_router
from .locked_ask import router as locked_ask_router
from . import voice as _voice
from .gifs import router as gifs_router
from . import approval_policy, approvals, auth_exchange, desktop_login, desktops, auth_providers, bgtasks, calls, inbox, internal, location, memory_end, notify, ops_devices, pairing
from .openai_compat import router as openai_router
from .text_transform import router as text_transform_router
from .channels.routes import router as channels_router
from .history.routes import router as history_router
from .history.attachment_routes import router as attachment_router
from .shared_folders import router as shared_folders_router
from .project_memory import router as project_memory_router
from .feedback.routes import router as feedback_router
from .selfreview.routes import router as self_review_router
from .onboarding.routes import router as onboarding_router
from .onboarding.interview_routes import router as onboarding_interview_router
from .onboarding.import_routes import router as onboarding_export_router
from .feedback import logring as feedback_logring, service as feedback_svc
from .work_folders import router as work_folders_router
from .artifacts.routes import router as artifacts_router
from .artifact_share import router as artifact_share_router
from .maptiles import router as maptiles_router
from .map_basemap import router as map_basemap_router
from .project_folders_routes import router as project_folders_router
from .notes import router as notes_router
from .notes_markdown import router as notes_markdown_router
from .notes_share import router as notes_share_router
from .wiki import router as wiki_router
from .project_hub import router as project_hub_router
from .tasks.routes import router as tasks_router
from .tasks.internal_api import router as tasks_internal_router
from .finance.internal import router as finance_internal_router
from .items.routes import router as items_router, internal as items_internal_router
from .agents import router as agents_router
from .agents.roster_routes import router as agents_roster_router
from .agents.activity_routes import router as agents_activity_router
from .crews.routes import router as crews_router
from .graph_refresh import router as graph_refresh_router
from .approval_policy_settings import router as approval_policy_router
from .unattended_stop import router as unattended_stop_router
from .filing.routes import router as filing_router
from .filing.cards_routes import router as filing_cards_router
from .filing.session_routes import router as filing_session_router
from .filing import custodian as _filing_custodian, adapters as _filing_adapters
from .safety_settings import router as safety_router
from .search_gateway_admin import router as search_gateway_router
from .agents.notes_routes import router as agent_notes_router
from .agents.tool_modes import router as agent_tool_modes_router
from .agents.triggers_routes import router as agent_hooks_router, hooks_router as agent_webhook_router
from .browser.routes import router as browser_router
from .browser.credentials import router as credential_router
from .importers.owi import router as owi_router
from . import urgent_call
from . import assistant_call
from . import assistant_contact
from .video_calls import public as video_public, routes as video_routes, service as video_service
from . import checkins, followups, lifecycle, mcp_client, notes_push, schedules, timers, turns
from . import app_settings, call_lookup, chat_prefs, features
from .proactive import engine as proactive_engine
from .proactive.routes import router as proactive_router
from .people_proactive.routes import router as people_proactive_router
from .people_ingest.routes import router as people_ingest_router
from .people_page import router as people_page_router
from .needs_you_routes import router as needs_you_router
from .mail_routes import router as mail_router
from .mailclient.routes import router as mail_client_router
from .mail_profiles import router as mail_profiles_router
from .secret_card_routes import disco as discovery_router
from .secret_card_routes import router as secret_card_router
from .share_card import router as share_card_router
from .skills.routes import router as skills_router
from .hub.routes import router as hub_router
from . import datadir
from .agenda.routes import router as agenda_router
from .booking import jobs as booking_jobs, public as booking_public
from .booking.routes import router as booking_router
from .news.routes import router as news_router
from . import code as code_mod
from . import paid_models
from . import modules as _modules
from .capabilities import router as capabilities_router

# Optional modules (assist/modules.py): finance (1.9k lines of routers and tools) loads only when its switch or ERI_MODULES says so. The finance
# tool modules register on import, the routers are included below in the order they always had (writes BEFORE the view's catch-all GET).
_FINANCE_ROUTERS = _modules.load("finance")  # SPEC §900, §919, §936, §937, §942, §943

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx logs every request URL at INFO: query strings carry coordinates
# (Nominatim, SPEC §40.5) and API keys (Dawarich's `api_key`). Warnings only.
logging.getLogger("httpx").setLevel(logging.WARNING)

# Share with ERI: the multipart files stay in MEMORY (never on disk).
# Starlette by itself spills every part over 1 MB to a temporary file; here the
# memory cap is that of the attached files (FILE_MAX_BYTES, 50 MB).
from starlette.formparsers import MultiPartParser as _MPP  # noqa: E402
_MPP.spool_max_size = max(_MPP.spool_max_size, attachments.max_bytes() + 1024 * 1024)


@asynccontextmanager
async def _lifespan(_app):
    # SPEC §217: restart counters (and whether the previous process was killed)
    lifecycle.startup()
    secure_defaults.warn_at_startup()
    lifecycle.start_lag_monitor()
    from . import suspended
    if suspended.enabled():                  # SPEC §219: rows older than their TTL leave the note
        suspended.purge()
    # /data stores: 0600/0700 for what exists and for what the stores create
    datadir.secure()
    try:                                      # SPEC §850.7: voice test files past their retention
        _voice.purge_test_files()
    except Exception:  # noqa: BLE001 — never blocks the start
        logging.getLogger("brain-assist").exception("voice-test purge")
    # a wake phrase the catalogue no longer has is rewritten once to the default (SPEC §178.5)
    try:
        if app_settings.heal_store():
            logging.getLogger("brain-assist").info("app settings: retired wake phrase migrated")
    except Exception:  # noqa: BLE001 — unreadable store: the Assist starts anyway
        logging.getLogger("brain-assist").exception("app settings: wake phrase migration")
    # P9: background jobs left half-done by a restart -> back in the queue
    try:
        n = bgtasks.recover()
        if n:
            logging.getLogger("brain-assist").warning("lavori in background ripresi: %d", n)
    except Exception:  # noqa: BLE001 — /data not mounted: the Assist starts anyway
        logging.getLogger("brain-assist").exception("ripristino dei lavori in background")
    bgtasks.start_worker()
    # B6: requests left `approved` by a restart (execution interrupted or
    # never started): outcome unknown, never run again, the owner is told
    try:
        n = await approvals.recover()
        if n:
            logging.getLogger("brain-assist").warning("approvazioni interrotte da un riavvio: %d", n)
    except Exception:  # noqa: BLE001
        logging.getLogger("brain-assist").exception("ripristino delle approvazioni")
    approvals.start_sweeper()
    from . import ephemeral as _ephemeral
    _ephemeral.start_sweeper()            # SPEC §713.16: temporary sessions expire without waiting for another request
    from . import instance as instance_settings
    instance_settings.start()             # Sistema → Istanza: seed + refresh from eri-brain-api
    timers.start_worker()                 # SPEC §33: ends the in-chat timers
    notes_push.start_worker()             # SPEC §188.2: ERI Note reminders
    followups.start_worker()              # SPEC §48: «ricontrolla tra 10 minuti» (check again in 10 minutes)
    checkins.start_worker()               # ERI Health: check-ins re-asked until answered
    assistant_contact.start_worker()      # the assistant's card in the people's contacts (ASSISTANT_CONTACT_SYNC): reconcile
    assistant_call.start_worker()         # the assistant phones ERI Phone (ASSISTANT_OUTBOUND_CALLS, off by default)
    video_service.start_worker()          # video-call links (VIDEO_CALLS_ENABLED, off by default): closes the rooms of expired calls
    urgent_call.start_worker()            # the assistant rings the person (URGENT_CALL_ENABLED, off by default): expiry, retry
    proactive_engine.start_worker()       # SPEC §164: the proactive event inbox
    from .tasks import shared as task_shared
    task_shared.start_worker()            # §36.9: shared lists' batched notifications, pending shares
    from .tickets import notifier as ticket_notifier
    ticket_notifier.start_worker()        # SPEC §59: assigned / comment / closed pushes (work spaces)
    from .tickets import files_sweep as ticket_files_sweep
    ticket_files_sweep.start_worker()     # SPEC §64: files of attachments no ticket references
    from .skills import style_pin as skills_style_pin
    skills_style_pin.start_worker()       # SPEC §831: people who had the response style on by default are pinned to «on»
    from . import trash as trash_purge
    trash_purge.start_worker()            # SPEC §74: the 30-day trash, emptied daily
    from . import undo_log
    if undo_log.enabled():
        undo_log.purge()
    try:
        from . import mail_card
        mail_card.recover()               # SPEC §263: a send inside its window fails closed
        from . import mail_outbox
        mail_outbox.start_scheduler()     # ERI Mail M5: send later, retry and `unknown` resolution (a no-op until a card exists)
    except Exception:  # noqa: BLE001 — a card store problem must not stop the server
        logging.getLogger("brain-assist").exception("mail cards: recover failed")
    undo_log.start_worker()               # SPEC §235: retention of the undo log (flag UNDO_LOG)
    booking_jobs.start_worker()           # SPEC 952: expiry, reconciliation and retention of bookings
    from .tickets.sync import worker as ticket_sync
    ticket_sync.start_worker()            # SPEC §68: tracker sync, inbound (TICKETS_SYNC_ENABLED)
    from .tickets.sync import hooks as ticket_hooks
    await ticket_hooks.start_listener()   # SPEC §70: the webhook-only port, when webhooks are on
    # P7: calls left half-done by a restart -> back in the queue
    try:
        n = calls.recover()
        if n:
            logging.getLogger("brain-assist").warning("chiamate riprese: %d", n)
    except Exception:  # noqa: BLE001
        logging.getLogger("brain-assist").exception("ripristino delle chiamate")
    calls.start_worker()
    # P9: end-of-conversation memory (sweeper; pending conversations
    # live on disk and survive the restart)
    try:
        n = memory_end.recover()
        if n:
            logging.getLogger("brain-assist").warning("memoria di fine conversazione: riprese %d", n)
    except Exception:  # noqa: BLE001
        logging.getLogger("brain-assist").exception("ripristino della memoria di fine conversazione")
    memory_end.start_worker()
    # SPEC §152: «Non va» reports left queued or running by a restart run again
    try:
        feedback_svc.recover()
    except Exception:  # noqa: BLE001
        logging.getLogger("brain-assist").exception("«Non va»: recovery at startup")
    # SPEC §34 / harness review #7: context windows read once here and
    # refreshed by a worker, never looked up in a turn
    from . import context as ctx_budget
    try:
        await ctx_budget.start()
    except Exception:  # noqa: BLE001
        logging.getLogger("brain-assist").exception("context windows at startup")
    # MCP servers (SPEC §19): refresh stale tool lists in the background;
    # scheduled tasks (SPEC §20): recover interrupted runs, start the loop.
    try:
        await mcp_client.refresh_stale()
    except Exception:  # noqa: BLE001
        logging.getLogger("brain-assist").exception("MCP: refresh at startup")
    await schedules.start()
    await code_mod.scheduled.start()      # scheduled ERI Code sessions (SPEC §803), off unless CODE_SCHEDULES=1
    from . import alias_check
    alias_check.start()                   # logs every model alias LiteLLM no longer serves
    paid_models.start()                   # the chat key may use every paid model (access group), hourly
    from .agents import studio as agent_studio
    agent_studio.startup_reconcile()      # B1/B2: links of the agents/servers made before the Studio
    from . import work_folders
    work_folders.start()                  # SPEC §98: one-time reconciliation of the work folders
    from .mailclient import resume as _mail_resume
    _mail_resume.start()                  # ERI Mail: a backfill that was running when the process died is taken again
    # ERI Code (SPEC §25): follow again the sessions that were running
    try:
        n = code_mod.service.recover()
        if n:
            logging.getLogger("brain-assist").warning("ERI Code: sessions followed again: %d", n)
    except Exception:  # noqa: BLE001
        logging.getLogger("brain-assist").exception("ERI Code: recovery at startup")
    # P9: WhatsApp channel (wa-bridge sidecar), only if configured. Also registers
    # its own client in notify() as a delivery channel.
    from .channels import whatsapp
    whatsapp.CHANNEL = whatsapp.build()
    if whatsapp.CHANNEL is not None:
        whatsapp.CHANNEL.start()
        notify.set_whatsapp_sender(whatsapp.CHANNEL.sender())
    try:
        yield
    finally:
        # SPEC §16.8.1: a deploy must not cut off the answers being written
        # (SPEC §217: draining is already set by `assist.serve` at SIGTERM; set
        # it here too for a run under another launcher)
        lifecycle.mark_draining()
        summary: Dict[str, Any] = {}
        try:
            try:
                summary = await turns.shutdown(lifecycle.drain_budget())
            except Exception:  # noqa: BLE001 — shutting down anyway
                logging.getLogger("brain-assist").exception("shutdown: waiting for running turns")
            if whatsapp.CHANNEL is not None:
                notify.set_whatsapp_sender(None)
                await whatsapp.CHANNEL.stop()
                whatsapp.CHANNEL = None
            await bgtasks.stop_worker()
            await approvals.stop_sweeper()
            await _ephemeral.stop_sweeper()
            await instance_settings.stop()
            await timers.stop_worker()
            await notes_push.stop_worker()
            await followups.stop_worker()
            await checkins.stop_worker()
            await assistant_contact.stop_worker()
            await assistant_call.stop_worker()
            await urgent_call.stop_worker()
            await video_service.stop_worker()
            await proactive_engine.stop_worker()
            await task_shared.stop_worker()
            await ticket_notifier.stop_worker()
            await ticket_files_sweep.stop_worker()
            await trash_purge.stop_worker()
            await undo_log.stop_worker()
            await ticket_sync.stop_worker()
            await ticket_hooks.stop_listener()
            await calls.stop_worker()
            await memory_end.stop_worker()
            await ctx_budget.stop()
            await schedules.stop()
            await code_mod.scheduled.stop()
            await work_folders.stop()
            from .mailclient import resume as _mail_resume
            await _mail_resume.stop()
            await code_mod.service.stop_watchers()
            await lifecycle.stop_lag_monitor()
            # the history store's queued writes, after every worker that could still write one (at least 2 s even
            # when the turn drain used the budget: the queue empties in a few ms, the grace keeps an 8 s margin)
            from .history import store as history_store
            summary["history_unwritten"] = (await asyncio.to_thread(
                history_store.close_all, max(2.0, lifecycle.remaining())))["unwritten"]
            await http.aclose()
        finally:
            lifecycle.mark_clean(summary)   # a raising stop_* must not look like a SIGKILL


feedback_logring.install()            # SPEC §152: the last warnings, for the «Non va» trace
app = FastAPI(title="brain-assist", version=__version__, lifespan=_lifespan, **secure_defaults.docs_kwargs())
app.add_middleware(secure_defaults.SecurityHeaders)
app.add_middleware(bodylimit.AudioBodyLimit)  # audio uploads: refused by size before the form is spooled
app.add_middleware(ratelimit.IpLimit)  # SPEC §909: the opt-in per-address tier (off by default)
app.add_middleware(video_public.HostGuard)    # video calls: on the call host ONLY /c/ exists; /c/ exists nowhere else
app.add_middleware(booking_public.HostGuard)  # SPEC 952: on the public booking host ONLY /b/ exists; /b/ exists nowhere else
app.include_router(attachment_router)  # open a chat attachment (SPEC attachment viewer)
app.include_router(app_router)
from .files_session import router as _files_session_router  # noqa: E402
app.include_router(_files_session_router)  # short-lived ERI Files token for the apps
for _finance_router in _FINANCE_ROUTERS:  # source (SPEC §937), writes (§919, BEFORE the view's catch-all GET), portfolio switch (§942.11), view (§900)
    app.include_router(_finance_router)
app.include_router(app_spaces_router)  # spaces API for the apps, as the person (SPEC §56.4)
app.include_router(work_hub_router)  # project hub + ticket attachments (SPEC §61)
app.include_router(code_maps_router)  # code maps of a work project, the «Mappe» tab (SPEC §181)
app.include_router(code_maps_internal)  # code-runner's checks of automatic cloud maps (SPEC §181.15)
app.include_router(work_status_router)  # project status written by ERI + activity timeline (SPEC §105)
app.include_router(work_budget_router)  # per-project LLM budget (SPEC §106.3)
app.include_router(routines_router)     # project routines on the scheduler (SPEC §3)
app.include_router(eri_work_router)  # «Fai lavorare ERI» on a ticket (SPEC §85)
app.include_router(agent_gateway_router)  # agents: tickets with a policy and approvals (SPEC §66)
app.include_router(ticket_sync_router)  # a project's tracker: status, import preview, import (SPEC §68)
# SPEC §70: POST /hooks/github/{hook_id} is NOT on this port — it has its own
# listener (tickets/sync/hooks.py, TICKETS_WEBHOOK_PORT) serving that path only.
app.include_router(project_move_router)  # move a project to another space (SPEC §57)
app.include_router(text_transform_router)  # SPEC §797: Writing Tools (fix/rewrite/translate a selection)
app.include_router(push_router)  # notifiche UnifiedPush (SPEC 4.A)
app.include_router(app_brain_router)   # sezioni dell'app (Memorie, Diario, File, Mappa, Grafo, Sistema)
app.include_router(app_services_router)  # Finanza, Salute, Wiki, Meteo (sola lettura)
app.include_router(integrations_router)  # one status list for every integration (SPEC §107)
app.include_router(notify.router)       # P9: notification channel preferences
app.include_router(proactive_router)    # SPEC §164: proactive ERI (settings, log, proposals)
app.include_router(people_ingest_router)       # roadmap C2 ingest: settings and the candidates to confirm
app.include_router(people_page_router)         # the person page of the apps: the extras the phone's address book cannot show
app.include_router(people_proactive_router)   # roadmap C3: proposals about people (settings, dismiss, snooze)
app.include_router(discovery_router)      # Level 2 of the setup chat: the discovery file (SPEC §838.8)
app.include_router(secret_card_router)   # the secure setup card (flag SECRET_CARD)
app.include_router(share_card_router)    # SPEC §863: the share-link card's previews and file selection
app.include_router(mail_profiles_router)   # SPEC §845: mail profiles of the assistant mailboxes (owner only)
app.include_router(mail_router)         # SPEC §263: the composer card (the person's Send click)
app.include_router(mail_client_router)  # SPEC §941: ERI Mail, the native web mail client (read routes, off unless MAIL_CLIENT_ENABLED)
app.include_router(onboarding_router)   # import from another assistant, first run (SPEC §220)
app.include_router(onboarding_interview_router)   # the interview (SPEC §233)
app.include_router(onboarding_export_router)      # data-export importers (SPEC §234)
app.include_router(chat_prefs.router)   # ERI Chat prefs: show the reasoning (SPEC §37.3)
app.include_router(image_gen_router)    # SPEC §712: the composer's image mode: offered? which models?
app.include_router(features.router)      # «From core to full»: what is available now (SPEC §245)
app.include_router(app_settings.router)  # app settings edited on the web, apps in parity (SPEC §182)
from . import undo_log_routes  # noqa: E402
from .builder import routes as builder_routes  # noqa: E402
app.include_router(builder_routes.router)  # the Studio's Architect zone: secrets vault, undo, status (SPEC §814)
app.include_router(undo_log_routes.router)  # owner/person counts of the undo log (SPEC §235)
app.include_router(_voice.earcons_router)      # assistant pill voice cues (SPEC §41)
app.include_router(skills_router)       # ERI Skills (SPEC §42)
app.include_router(hub_router)          # agents and skills hub (SPEC §42.12)
app.include_router(inbox.router)        # notification archive («Notifiche» section)
app.include_router(bgtasks.router)      # P9/P5: lavori in background
app.include_router(internal.router)     # P9: push (legacy-compatible route), jobs, status
app.include_router(capabilities_router)  # modular core: the switches and add-ons eri-brain-api merges into GET /v1/capabilities
from .erase import router as erase_router  # noqa: E402
app.include_router(erase_router)       # GDPR art. 17: sweep of the SQLite stores for eri-brain-api's /v1/admin/erase
app.include_router(openai_router)      # P9: /v1/chat/completions, /v1/models
app.include_router(channels_router)    # P9: /v1/channels/* (stato WhatsApp, messaggi del segretario)
app.include_router(call_lookup.router)  # SPEC §189.12: online lookup of unknown numbers (opt-in)
app.include_router(calls.caller_router)  # P7a: /v1/app/caller (caller card, number index)
app.include_router(video_routes.router)  # video-call links /v1/calls/video: BEFORE calls.router, whose /v1/calls/{cid} would take it (404 while VIDEO_CALLS_ENABLED is off)
app.include_router(calls.router)         # P7b: /v1/calls (registrazioni -> trascrizione -> Monica)
app.include_router(gifs_router)         # ERI Messaggi: GIF search proxied for the phone (off without GIF_PROVIDER/GIF_API_KEY)
app.include_router(_voice.test_router)    # SPEC §850.7: /v1/app/voice-test (opt-in test-session upload)
app.include_router(locked_ask_router)    # SPEC §850.5: /v1/app/locked-ask (lock screen, read-only closed toolset)
app.include_router(_voice.me_voice_router)  # docs/dev/voice-profile.md: /v1/me/voice-profile (+ wake word) and /v1/me/wake-word
app.include_router(_voice.profile_router)  # SPEC §850.6: /v1/app/voice-profile (one encrypted profile per person, all devices)
app.include_router(messaging_router)    # ERI Messaggi roadmap 5+7: /v1/messaging/* (trascrivi/riassumi, pending-replies)
app.include_router(location.router)     # consent to location sharing
app.include_router(approval_policy.router)  # SPEC §225: approval policy (owner-only settings, off by default)
app.include_router(credential_router)   # SPEC §233: blind relay for the credential hand-off (flag, default off)
app.include_router(approvals.router)    # P9 ops: approvals from the phone of actions on the server
app.include_router(approvals.conversation_router)  # SPEC §47.2: pending approval cards of a chat
app.include_router(browser_router)      # SPEC §157: live view of ERI's browser, saved logins
app.include_router(ops_devices.router)  # phones that may ask for / approve server actions
app.include_router(pairing.router)      # «Collega l'app»: one-time QR code -> token (audit #21)
app.include_router(desktop_login.router)  # ERI Desktop: sign in through the system browser (SPEC §208)
app.include_router(desktops.router)       # ERI Desktop as a device: list/revoke (computer use, off by default)
app.include_router(auth_exchange.router)  # «Accedi con Pocket ID»: provider id_token -> token (SPEC §94)
auth_providers.load_plugins()             # ERI_AUTH_PLUGINS: non-OIDC sign-in types (SPEC §94.5)
app.include_router(notes_markdown_router)  # notes as Markdown: export/import (SPEC §784.2b); BEFORE `/{note_id}`
app.include_router(notes_share_router)    # sharing one note on the files provider (SPEC 1001 N3); BEFORE `/{note_id}`
app.include_router(notes_router)          # notes for ERI Note (SPEC §24)
app.include_router(wiki_router)           # the native wiki, proxied to eri-brain-api (SPEC §806)
app.include_router(project_hub_router)    # one project id; rows «Chat · N», «Wiki · N» (SPEC §809)
app.include_router(webpush_router)         # SPEC §434: Web Push for the web chat
app.include_router(apns_router)            # SPEC §460: APNs for the iOS apps
app.include_router(notes_push.router)     # ERI Note reminders (SPEC §188.2)
app.include_router(tasks_router)          # tasks for ERI Task, on CalDAV/Vikunja (SPEC §36)
app.include_router(tasks_internal_router)  # a person's tasks for eri-brain-api (SPEC §36.11)
app.include_router(finance_internal_router)  # a person's net worth and accounts for the ask layer of eri-brain-api
app.include_router(items_router)          # tasks + tickets in one read-only list (/v1/items)
app.include_router(items_internal_router)  # the same for eri-brain-api (dashboard, MCP)
app.include_router(project_folders_router)  # project folders (SPEC §21), before the history's
app.include_router(work_folders_router)  # work projects ⇄ chat folders, «Trasforma in progetto» (SPEC §98)
app.include_router(work_merge_router)    # «Unisci a un progetto»: merge personal folder into work project (SPEC §98.9)
app.include_router(feedback_router)     # «Non va» on an answer → diagnosis → ticket (SPEC §152)
app.include_router(self_review_router)  # the weekly review: recurring problems → proposals (SPEC §168)
app.include_router(history_router)      # conversation history (SPEC §16)
app.include_router(project_memory_router)  # memory of a shared work project, through the space scope
app.include_router(shared_folders_router)  # shared chat folders (SPEC §805, SHARED_FOLDERS)
app.include_router(_voice.live_router)         # Live Brain View: SSE + memory->node resolver, off by default (SPEC §221)
app.include_router(approval_policy_router)   # the approval policy of ERI Code (before `/v1/app/settings/{…}`)
app.include_router(unattended_stop_router)   # emergency stop of unattended agents (owner only; before `/v1/app/settings/{…}`)
app.include_router(filing_cards_router)
app.include_router(filing_session_router)
if _filing_custodian.enabled():            # the Files custodian's tools (SPEC §999.9b): FILING_CUSTODIAN, off by default
    _filing_custodian.register_tools()
if _filing_adapters.chat_enabled():            # «keep this chat file in ERI Files» (SPEC §999.3 chat_export): FILING_CHAT_EXPORT, off by default
    _filing_adapters.register_tools()
app.include_router(filing_router)            # the filing assistant: settings + space policy (SPEC §999), FILING_MODE off by default; BEFORE `/v1/app/settings/{…}`
app.include_router(search_gateway_router)   # ERI Search settings (administrator, off unless configured)
app.include_router(safety_router)          # the person's safety settings (SPEC §857): BEFORE `/v1/app/settings/{…}`
app.include_router(graph_refresh_router)   # a graph refresh after an approval (SPEC §854.14)
app.include_router(crews_router)           # agent crews (SPEC §854), CREWS flag
app.include_router(agents_roster_router)  # agent roster and home channel (SPEC §425): BEFORE `/v1/agents/{id}`
app.include_router(agents_activity_router)  # who-does-what list, off unless AGENTS_ACTIVITY: BEFORE `/v1/agents/{id}`
app.include_router(agents_router)       # custom agents (SPEC §17)
app.include_router(agent_tool_modes_router)  # per-agent tool authorisation: allow / ask / deny (SPEC §891)
app.include_router(agent_notes_router)  # an agent's scratchpad notes: view, edit, undo (SPEC §422)
app.include_router(agent_hooks_router)  # an agent's triggers: webhook, event, mail; off unless AGENT_TRIGGERS_ENABLED (SPEC §426)
app.include_router(agent_webhook_router)  # POST /v1/hooks/agent/{id}: HMAC-signed, LAN/VPN only, NOT in the edge allowlist (SPEC §426)
app.include_router(owi_router)          # Open WebUI import (SPEC §17.5)
app.include_router(artifacts_router)    # artifacts (SPEC §18)
app.include_router(artifact_share_router)  # share an artifact with a link (docs/dev/share-sources.md)
app.include_router(maptiles_router)     # map tiles proxy for map artifacts (SPEC §102)
app.include_router(map_basemap_router)  # basemap of the dashboard Map tab: self-hosted or external provider (SPEC §825)
app.include_router(timers.router)       # in-chat timers (SPEC §33)
app.include_router(followups.router)    # follow-ups (SPEC §48)
app.include_router(checkins.router)     # check-ins to their owner only (ERI Health therapies)
if urgent_call.enabled():               # URGENT_CALL_ENABLED, off by default: the tool exists only when on
    urgent_call.register_tools()
if assistant_call.enabled():             # ASSISTANT_OUTBOUND_CALLS, off by default: the tool exists only when on
    assistant_call.register_tools()
app.include_router(assistant_call.router)  # every route answers 404 while the flag is off
app.include_router(video_public.router)  # the PUBLIC guest page under /c/ (answers only on the call host)
app.include_router(urgent_call.router)  # the assistant rings the person: every route answers 404 while the flag is off
app.include_router(agenda_router)       # ERI Agenda: brief prefs, phone calendar (SPEC §35)
app.include_router(booking_router)      # ERI Booking: the owner's management API (SPEC 952)
app.include_router(booking_public.router)  # ERI Booking: the PUBLIC pages under /b/ (SPEC 952; answers only on the booking host)
app.include_router(news_router)         # ERI News: filtered stream + newsletter (SPEC §96)
app.include_router(mcp_client.router)   # connected MCP servers (SPEC §19)
app.include_router(schedules.router)    # scheduled tasks (SPEC §20)
app.include_router(schedules.automations_router)  # every recurring job of a person, read-only (SPEC §876)
app.include_router(schedules.exact_router)  # exact-time rows of the system jobs, off by default (SPEC §890)
app.include_router(code_mod.router)     # ERI Code + model registry (SPEC §25)
app.include_router(code_mod.forks.router)  # ERI Code: local forks of a project (SPEC §86)
app.include_router(code_mod.local_llm.router)  # the eri CLI's models, relayed to code-egress (SPEC §93.5)
app.include_router(code_mod.cli_work.router)  # tickets and work context of one work space for the eri CLI (SPEC §497)
app.include_router(code_mod.cli_capture.router)  # the CLI's session capture (SPEC §810)
app.include_router(code_mod.cli_secret.router)  # the CLI's secure setup card (SPEC §838.6), off by default
app.include_router(code_mod.cli_brain.router)  # a narrow window on the Second Brain for the eri CLI (SPEC §482)
app.include_router(code_mod.cli_sync.router)  # the eri CLI's sessions mirrored read-only (SPEC §253)
app.include_router(code_mod.scheduled.router)  # scheduled ERI Code sessions (SPEC §803), off by default
app.include_router(code_mod.cli_remote.router)  # remote control of the eri CLI, read-only turns (SPEC §580), off by default
from .local_models_routes import router as local_models_router
app.include_router(local_models_router)  # the one local model list + per-surface sampling (owner)
from .job_models import router as job_models_router
app.include_router(job_models_router)  # the model + thinking of each background job (owner; SPEC 840)
from .google_access_routes import router as google_access_router
app.include_router(google_access_router)  # GOOGLE_ACCESS mode + MCP health (administrators; SPEC §866)
app.include_router(paid_models.router)  # paid API models via LiteLLM (SPEC §25.15)
from .usage import router as _usage_router  # noqa: E402
app.include_router(_usage_router)  # GET /v1/usage: what the assistant used (SPEC §1007)
app.include_router(code_mod.github_app.router)  # the install's GitHub App, opt-in (SPEC §72)
app.include_router(code_mod.github_users.router)  # «Connetti GitHub» for every person (SPEC §89)
app.include_router(code_mod.forges.router)  # ERI Code: GitHub / Forgejo connections (SPEC §25.13)
app.include_router(code_mod.repo_inventory.router)  # repos primary/mirror proposal (SPEC §52)
app.include_router(code_mod.project_catalog.router)  # project catalog + link management (SPEC §55)
app.include_router(code_mod.new_project.router)  # «Nuovo progetto»: repo/fork + folder + project (SPEC §112)
app.include_router(code_mod.project_artifacts.router)  # a project's artifacts for ERI Code (SPEC §147)
app.include_router(code_mod.browse.router)  # read-only file browser of projects and sessions (SPEC §147)
app.include_router(needs_you_router)  # «Serve a te»: the person's one card, off unless NEEDS_YOU_ENABLED (SPEC §421)

# Add-on packages (ERI_EXTENSIONS, default none): each registers its own routers here, without editing this file.
from .extensions import load_extensions  # noqa: E402

load_extensions(app)

# Added LAST, so it is the OUTERMOST middleware: route template, status and duration of every request,
# the per-address 429s included (assist/access_log.py)
from . import access_log  # noqa: E402

app.add_middleware(access_log.AccessLog)


@app.exception_handler(StarletteHTTPException)
async def _http_exc(request: Request, exc: StarletteHTTPException):
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        return JSONResponse(body(exc.detail["code"], exc.detail.get("message", "")),
                            status_code=exc.status_code, headers=exc.headers)
    return JSONResponse(body(f"http.{exc.status_code}", str(exc.detail)), status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def _val_exc(request: Request, exc: RequestValidationError):
    first = (exc.errors() or [{}])[0]
    loc = ".".join(str(x) for x in first.get("loc", []))
    return JSONResponse(body("request.invalid", f"{loc}: {first.get('msg', 'invalid')}"),
                        status_code=422)


@app.exception_handler(Exception)
async def _any_exc(request: Request, exc: Exception):
    logging.getLogger("brain-assist").exception("errore non gestito")
    return JSONResponse(body("internal", type(exc).__name__), status_code=500)


@app.get("/health")
async def health():
    """Liveness for the Docker healthcheck: static and instant on purpose."""
    # SPEC §217: how much work a restart would cut (integers only, no auth:
    # the idle-aware deploy script polls it)
    return {"status": "ok", "version": __version__, **lifecycle.active()}


@app.get("/health/deep")
async def health_deep():
    """Workers' heartbeats, databases, /data, LiteLLM; 503 when a critical
    part is down (review 2026-10-13, #2). No auth, no personal data."""
    from . import health as health_mod
    code, out = await health_mod.deep()
    return JSONResponse(out, status_code=code)


@app.get("/metrics")
async def metrics():
    """Prometheus scrape (no auth, no personal data: counts and states). Internal network only."""
    from brain_core import prom
    from . import health as health_mod
    return Response(health_mod.metrics_text(), media_type=prom.CONTENT_TYPE)


@app.get("/v1/broker/jwks")
async def broker_jwks():
    """Public keys of the connector broker (SPEC §32): tool servers verify
    `X-Brain-Identity` with them. Public by design, no auth."""
    from .mcp_client import broker
    return broker.jwks()


@app.get("/v1/me")
async def me(p: Principal = Depends(require_principal)):
    # /v1/me is the PERSON, never the work space the request was made in
    # (SPEC §53): a space principal carries the space's scope and name, so the
    # person's name comes from the registry and the space goes in `space`.
    from . import brain, spaces
    from .config import assistant_name, assistant_name_source

    who = spaces.person(p)
    await brain.registry()          # (cached) so the person's own assistant name is known
    persona = await prompt.persona_text(p)
    display_name = p.display_name
    if getattr(p, "space", None) is not None:
        reg = await brain.registry()
        display_name = ((reg.get("users") or {}).get(who) or {}).get("display_name") or who.capitalize()

    out = {"user_id": who, "scope": list(p.scopes), "declared_scope": p.declared_scope,
           "token_name": p.token_name, "display_name": display_name,
           "persona": persona[:600], "server_version": __version__}
    space_info = spaces.notify_space(p)
    if space_info is not None:
        out["space"] = space_info
    # Name the client apps show for the assistant (SPEC 1.2): an instance
    # setting (ASSISTANT_NAME, or Sistema → Istanza), never a name baked into
    # a client.
    # Resolved for the caller: their own name, else the instance's, else ERI (`assistant_name_source` says which).
    out["assistant_name"] = assistant_name(who)
    out["assistant_name_source"] = assistant_name_source(who)
    # Video-call links: the apps hide the feature unless `video_calls` is true and lock the encryption toggle unless
    # `video_calls_e2ee_off` is true. Same flags as GET /v1/capabilities (modules.video_calls and top-level).
    vc = video_service.capability()
    out["modules"] = {"video_calls": vc["video_calls"]}
    out.update(vc)
    return out


class AssistantNameIn(BaseModel):
    name: Optional[str] = None      # null (or empty): forget the person's own name, the instance's applies again


@app.put("/v1/me/assistant-name")
async def put_my_assistant_name(body: AssistantNameIn, p: Principal = Depends(require_principal)):
    """Set (or clear, with null) the name THIS person gives their assistant. Refused names are a 422 with the stable
    code `assistant_name.<reason>` (invalid_chars, too_long, no_letter, reserved, empty, invalid_type). Answers with
    the same fields as `GET /v1/me`."""
    from urllib.parse import quote
    from . import brain, spaces
    from .config import assistant_name, assistant_name_source
    from brain_core import assistant_name as an

    who = spaces.person(p)
    raw = body.name
    if raw is not None and raw.strip() == "":
        raw = None
    if raw is not None:
        clean, why = an.check_assistant_name(raw)
        if clean is None:
            raise ApiError(422, f"assistant_name.{why}", "that is not an acceptable name for the assistant")
        raw = clean
    try:
        await brain._req("PUT", brain._m(f"/v1/internal/users/{quote(who, safe='')}/assistant-name"), json={"name": raw})
    except ApiError as e:
        up = getattr(e, "upstream_code", "") or ""
        if up.startswith("assistant_name."):
            raise ApiError(422, up, "that is not an acceptable name for the assistant")
        raise
    brain._REG["exp"] = 0.0          # re-read the registry now, not in ten minutes
    await brain.registry()
    if assistant_contact.person_enabled(who):         # the card in the person's contacts follows the name (spec 1005)
        assistant_contact.sync_soon(who, on=True)
    return {"user_id": who, "assistant_name": assistant_name(who), "assistant_name_source": assistant_name_source(who)}


class DeviceTool(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    parameters: Dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    risk: str = "low"


class AssistIn(BaseModel):
    session_id: Optional[str] = Field(None, max_length=64)
    # empty allowed only with an image (multipart): the orchestrator checks it
    text: str = Field("", max_length=8_000)
    context: Optional[Dict[str, Any]] = None
    device_tools: Optional[List[DeviceTool]] = None
    model: Optional[str] = None
    # Conversation history (SPEC §16): continue a stored conversation; with
    # `parent_id` the new message branches off an earlier one (edit & resend).
    conversation_id: Optional[str] = Field(None, max_length=64)
    parent_id: Optional[str] = Field(None, max_length=64)
    # SPEC §350: id of the earlier message of `conversation_id` this one replies to
    reply_to: Optional[str] = Field(None, max_length=64)
    # Declared client (`chat`, `assist`, `voice`, `quick`...): the channel,
    # hence the category, of a conversation this session creates (SPEC §16.5).
    # Default: `app` (category `chat`).
    client: Optional[str] = Field(None, max_length=16)
    # Custom agent of this turn (SPEC §17), overriding the conversation's;
    # "none" = plain ERI.
    agent_id: Optional[str] = Field(None, max_length=64)
    # answer to a question card (SPEC §22): {ask_id, answers:[{title, selected, other}]}
    ask_answer: Optional[Dict[str, Any]] = None
    # «Deep Search» toggle (SPEC §29.1): "deep_research" queues the research
    # for this message; other values are ignored.
    mode: Optional[str] = Field(None, max_length=32)
    # «Generate image» mode (SPEC §712): with `mode: "image"`, the image model the person chose
    image_model: Optional[str] = Field(None, max_length=120)
    # Agent Studio test chat (SPEC §17.7): an unsaved agent for this turn
    agent_draft: Optional[Dict[str, Any]] = None
    # Thinking controls (SPEC §37.3.1): explicit thinking on/off and reasoning level.
    thinking: Optional[bool] = None
    reasoning_level: Optional[str] = Field(None, max_length=16)
    # SPEC §842: the «Style» stop (-2..+2); absent = the chat's own, else the project's
    style: Optional[Any] = None
    # SPEC §713: a temporary chat. The first call (no `session_id`) opens a session that lives in memory only; the
    # next ones name it. Nothing is recorded; `POST /v1/assist/end` or the TTL throws it away.
    ephemeral: bool = False


async def _parse_assist(request: Request) -> tuple:
    """JSON or multipart (`audio` -> STT; `image` or, for compatibility,
    `screenshot` -> the turn's image, P3)."""
    ctype = request.headers.get("content-type", "")
    extra: Dict[str, Any] = {}
    if ctype.startswith("multipart/"):
        import json as _json
        import time as _t
        import asyncio as _aio
        form = await request.form()
        data: Dict[str, Any] = {}
        if form.get("json"):
            data = _json.loads(form["json"])
        for k in ("session_id", "text", "model", "conversation_id", "parent_id", "client",
                  "agent_id"):
            if form.get(k):
                data[k] = form[k]
        if form.get("context") and isinstance(form["context"], str):
            try:
                data["context"] = _json.loads(form["context"])
            except ValueError:
                raise ApiError(422, "request.invalid", "context: invalid JSON")
        image = form.get("image")
        if image is None:
            image = form.get("screenshot")          # field name before P3
        if image is not None:
            if not hasattr(image, "read"):
                raise ApiError(422, "image.invalid", "image must be a file part")
            raw = await image.read(vision.MAX_BYTES + 1)
            src = form.get("source") if isinstance(form.get("source"), str) else None
            # octet-stream o niente: decidono i byte (vision._sniff)
            ct = image.content_type if (image.content_type or "").startswith("image/") else None
            extra["image"] = await _aio.to_thread(vision.from_bytes, raw, ct, src or "screen")
        # Share with ERI: one or more `file` fields (any type, cap
        # FILE_MAX_BYTES each, FILE_MAX_COUNT in total). The name is that
        # of the part; the real type is decided by the bytes.
        parts = [f for f in form.getlist("file") if hasattr(f, "read")]
        if len(form.getlist("file")) != len(parts):
            raise ApiError(422, "file.invalid", "file must be a file part")
        if len(parts) > attachments.max_count():
            raise ApiError(413, "file.too_many", f"at most {attachments.max_count()} files per turn")
        files = []
        for part in parts:
            raw = await part.read(attachments.max_bytes() + 1)
            files.append(await _aio.to_thread(attachments.from_bytes, raw, part.filename,
                                              part.content_type))
        if files:
            extra["files"] = files
        audio = form.get("audio")
        if audio is not None and hasattr(audio, "read"):
            t0 = _t.perf_counter()
            raw = await audio.read()
            data["text"] = await llm.transcribe(raw, audio.filename or "audio.wav",
                                                mime=audio.content_type or "audio/wav")
            extra["stt"] = round((_t.perf_counter() - t0) * 1000)
            extra["transcript"] = data["text"]
            if not data["text"]:
                raise ApiError(422, "stt.empty", "no speech recognised")
        try:
            return AssistIn(**data), extra
        except Exception as e:  # noqa: BLE001
            raise ApiError(422, "request.invalid", str(e)[:200])
    try:
        return AssistIn(**(await request.json())), extra
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ApiError(422, "request.invalid", str(e)[:200])


@app.post("/v1/assist")
async def assist(request: Request, p: Principal = Depends(require_principal)):
    import time as _t
    t0 = _t.perf_counter()
    req, extra = await _parse_assist(request)
    if req.conversation_id:
        # SPEC §128: a work conversation names its space; no X-Brain-Space needed
        from . import spaces
        from .history import service as history_svc
        conv = history_svc.store().get_conversation(req.conversation_id) or {}
        p = await spaces.narrow_to(p, conv.get("space_id"))
    if req.ephemeral and "stt" in extra:
        # REST audio is transcribed before the session is known (its log lines could carry text): voice is the WebSocket's
        from . import ephemeral as _eph
        raise _eph.unsupported("voice over REST")
    if req.ephemeral:
        sess = (orchestrator.get_session(p, req.session_id, create=False, ephemeral=True) if req.session_id
                else orchestrator.new_ephemeral_session(p))
    else:
        sess = orchestrator.get_session(p, req.session_id)
    if req.client:
        from .history import service as history
        client = req.client.strip().lower()
        if history.CHANNEL_RE.match(client):
            sess.client = client
    async with sess.lock:
        if req.device_tools is not None and not sess.ephemeral:
            orchestrator.set_device_tools(sess, [d.model_dump() for d in req.device_tools])
        res = await orchestrator.start_turn(
            p, sess, req.text, req.context, req.model, t0=t0,
            extra_timings={k: v for k, v in extra.items() if k == "stt"},
            image=extra.get("image"), files=extra.get("files"),
            conversation_id=req.conversation_id, parent_id=req.parent_id, agent_id=req.agent_id,
            reply_to=req.reply_to,
            input_kind="voice" if "stt" in extra else "text", ask_answer=req.ask_answer,
            mode=req.mode, image_model=req.image_model, agent_draft=req.agent_draft, client="api", thinking=req.thinking,
            reasoning_level=req.reasoning_level, style=req.style)
    out = res.as_dict()
    if extra.get("transcript"):
        out["transcript"] = extra["transcript"]
    if sess.ephemeral:
        out["ephemeral"] = True
    if sess.client == "assist":         # SPEC §893: the pill's «continue in Chat» (REST: the object, no spoken hint)
        from . import chat_handoff
        ho = chat_handoff.build(res.conversation_id, res.text, req.text, res.artifacts, res.steps)
        if ho:
            out["handoff"] = ho
    return out


class ActionResultIn(BaseModel):
    session_id: str
    id: str
    ok: bool
    result: Any = None
    error: Optional[str] = None


@app.post("/v1/assist/action_result")
async def action_result(req: ActionResultIn, p: Principal = Depends(require_principal)):
    sess = orchestrator.get_session(p, req.session_id, create=False)
    async with sess.lock:
        res = await orchestrator.resume_turn(sess, req.id, req.ok, req.result, req.error)
    return res.as_dict()


class EndIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


@app.post("/v1/assist/end")
async def assist_end(req: EndIn, p: Principal = Depends(require_principal)):
    """«Nuova conversazione» (New conversation) in the app: the conversation has ended now, the
    end-of-conversation memory does not wait for inactivity. Idempotent."""
    queued = memory_end.end_session(req.session_id, p.user_id, p.token_name, "app")
    s = orchestrator.SESSIONS.get(req.session_id)
    if s is not None and s.user_id == p.user_id and s.token_name == p.token_name:
        orchestrator.drop_session(req.session_id)      # SPEC §713: also artifacts and drafts of a temporary chat
    return {"session_id": req.session_id, "ended": True, "memory_queued": queued}


@app.get("/v1/assist/debug/{session_id}")
async def debug(session_id: str, p: Principal = Depends(require_principal)):
    sess = orchestrator.get_session(p, session_id, create=False)
    return {"session_id": sess.id, "user_id": sess.user_id,
            "turns_in_history": sum(1 for m in sess.history if m.get("role") == "user"),
            "pending_actions": list(sess.pending.awaiting) if sess.pending else [],
            "device_tools": list(sess.device_tools), "last_turn": sess.last_timings}


# WebSocket (P1)

app.add_api_websocket_route("/v1/assist/ws", _voice.assist_ws)
app.add_api_websocket_route("/v1/desktop/ws", desktops.desktop_ws)
# SPEC §91: live dictation (partials while speaking, then the final text)
app.add_api_websocket_route("/v1/app/transcribe/ws", _voice.dictation_ws)
