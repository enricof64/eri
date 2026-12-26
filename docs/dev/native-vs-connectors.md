# Native or connector: the parity matrix

**The rule.** For every ERI module, choosing the *native* implementation (native contacts and calendar, native files, native
finance, native mail features, ERI's own task and note stores, ERI's own memory engine) is a **choice**. A person or an
installation that does not select it must keep working exactly as before, with the existing systems behind connectors: an
external CRM, an external calendar suite, the previous file server and the document manager as ingest sources, the portfolio
wrapper, the mail connectors. Nothing may switch to native silently, a route of the external path may not disappear when native
is off, and nothing the external path needs may require a native table or service.

This page is the audit of that rule (2026-12-24, on `main` after the PIM phases, the Files F1b/F5 work, ERI Mail M0-M9, the
finance cash-flow phases CF0-CF4, the token and second-factor work). It says, per module: the selector, the states, the default for
a **new** install and for an **existing** one, what the external path covers, and the evidence, as `file::test`. `GAP` means
there was no test that proves it; the gap list at the end says what was done about each.

Reading it: *selector* is the variable or stored setting that decides; *both* is a real state only where a request can be served
by either side per person or per source (`n/a` where the design says one request goes to exactly one backend).

| | |
|---|---|
| Install profiles | `install.sh` and the compose files set **no** native flag and ship **no** native service (`eri-pim`, `eri-files`, `eri-mail` are not in `docker-compose.yml`). A new install is therefore on the external or empty side everywhere. |
| Defaults that are native | Only the memory engine (see Brain memory). It is listed, with its rollback, because it is the one place where the default is not the previous implementation. |

## Matrix

### Contacts

| | |
|---|---|
| Selector | `CRM_BACKEND` = `external` \| `pim` (brain-api, read at every call). The service side has `ERI_PIM_ENABLED` and the stored `pim.enabled`; the newer routes (`/v1/pim/*`, family tree, interactions, heatmap, commitments) sit behind `PIM_API=on` and per-feature stored flags (`pim.relations`, `pim.interactions`, `pim.photos`, `pim.sync`). |
| States | native off + external CRM (default) / native on. **Both: n/a**: a request goes to exactly one backend, and a down `eri-pim` is a 502, never a read of the old store. The only mix is the contact-sync adapter, which keeps address books and the external CRM in step and stays a separate adapter. |
| Default, new install | `external`; with no CRM configured the routes answer `503 CRM not configured` and the module is hidden. |
| Default, existing install | `external`, unchanged. Migration 0033 only adds an empty schema and the flag row `pim.enabled = false`. |
| External path covers | every `/v1/crm/*` route (contacts, notes with the sensitive-note rule, activities, reminders, birthdays, phone index, birthday toggle), `/v1/ask` contact lookups, the contact-warm cache, the ingest source for the CRM, the vCard sync. |
| Evidence | `eri-brain-api/tests/test_pim_golden.py::test_expected_is_up_to_date` (the real route functions against a fake external CRM, 38 contact steps, byte-compared to the committed answers); `test_pim_adapter.py::test_the_flags_are_off_by_default_and_a_down_service_is_an_error_not_a_fallback`; `test_crm_sensitive_notes.py`; `test_people_signals.py` and `test_people_photos.py::test_not_connected_and_the_backend_off` (the native-only routes answer `503 people.pim_required`, nothing else); `test_pim_passthrough.py::test_flag_off_is_the_default_and_nothing_leaves`; `eri-brain-ingest/test_ingest_monica.py`; `brain-assist/tests/test_people_proactive.py::test_without_the_pim_backend_it_is_inert_not_an_alarm`. New: `eri-brain-api/tests/test_external_mode_smoke.py::test_contacts_through_the_http_routes_with_every_native_flag_off`. |
| Status | covered. One native-on defect found and fixed (see gaps, G1). |

### Calendar

| | |
|---|---|
| Selector | `CALENDAR_BACKEND` = `external` \| `pim`; calendar sync links need `PIM_API=on` and `pim.sync`; scheduling (invitations) has its own stored flag, off. The person's own calendar server is the `caldav` connector, as before. |
| States | native off + external calendar suite (default) / native on / **both through sync links** (a person links a native calendar to an external one: two-way, preview first, off by default). The Google mirror is a separate worker and keeps working on either. |
| Default, new install | `external`; `install.sh --with-calendar` provisions a small CalDAV server, which is an external-protocol server, not the native service. |
| Default, existing install | `external`, unchanged. |
| External path covers | `/v1/calendar/{calendars,events}` (list, get, create with the 409/404/502 contract, patch, delete), `/v1/today`, the timeline, the calendar layer of `/v1/ask`, the agenda and booking code, the calendar ingest source, the Google mirror and two-way Google sync. |
| Evidence | `test_pim_golden.py::test_expected_is_up_to_date` (21 calendar steps against a fake CalDAV side, including read-only, uid-exists, offset and naive bounds); `test_calendar_access.py`, `test_calendar_alarm.py`, `test_calendar_foundation.py`, `test_calendar_transparent.py`; `test_google_sync.py`, `test_google_twoway.py`; `eri-brain-ingest/test_ingest_calendar.py` (including `test_registro_vuoto_si_comporta_come_prima`); `test_pim_adapter.py` (flags off by default); the dashboard hides the sync card on `pim.api_off`: `eri-brain-dashboard/tests/calendar-sync.test.mjs`. |
| Status | covered. |

### Tasks

| | |
|---|---|
| Selector | the `tasks` connector field `backend` = `caldav` (default) \| `internal` (ERI's own SQLite store) \| `vikunja`; `TASKS_STORE` only moves the internal file. Chosen per person. |
| States | external (`caldav`, `vikunja`) / native (`internal`), per person. Both: yes across people; for one person a store is chosen, and moving is explicit (`tasks/migrate.py`, Vikunja to CalDAV; internal and CalDAV is not built). |
| Default, new install | `caldav` (an unknown or empty slug falls back to `caldav`, never to `internal`). With no CalDAV linked the person is "not configured", not silently native. |
| Default, existing install | `caldav`, unchanged. |
| External path covers | the whole tasks API and tools against a Nextcloud-shaped CalDAV server, a plain CalDAV server (no vendor properties, shares answer 501 with a reason), and Vikunja; external-change notification. |
| Evidence | `brain-assist/tests/test_tasks_contract.py` (every route, parametrised over `caldav`, `caldav-generic`, `internal`, `vikunja`); `test_tasks_registry.py::test_unknown_slug_falls_back_to_caldav_and_empty_is_caldav`, `::test_vikunja_without_token_is_not_linked_and_never_caldav`; `test_tasks_external.py`; `test_tasks_flavor.py`. |
| Status | covered. |

### Files

| | |
|---|---|
| Selector | the file provider of the person's connector (`nextcloud`, generic `webdav`, `local_folder`, `eri-files`); ingest sources are switched with `INGEST_SOURCES_OFF` (source ids or connector keys, read at call time); the native server's RAG writer is `ERI_FILES_STAGE6` (off), its external-write policy `ERI_FILES_EXTERNAL_WRITES` (`report`). |
| States | external ingest only (default) / native service next to it (F1: it does not touch the previous file server's data, does not migrate, does not write into the RAG index) / both (the native compat WebDAV root keeps the hrefs the ingest keys documents on, so a source can be handed over without losing a document). The document manager remains an ingest source in every state. |
| Default, new install | no native service; sources are whatever connectors the person links; `local_folder` indexes a read-only folder. |
| Default, existing install | unchanged: the previous file server and the document manager are ingested exactly as before. |
| External path covers | listing, fetch, ownership routing by folder or tag, stale-delete breaker, doc ids and state keys equal to the raw hrefs, mirror, OCR through the OCR proxy. |
| Evidence | `eri-brain-ingest/test_ingest_nextcloud.py` (first cycle, unchanged etag skips download, changed file re-indexed, vanished file pruned), `test_ingest_webdav.py`, `test_ingest_paperless.py`, `test_ingest_local_folder.py`; `test_golden_nextcloud_doc_ids.py::...test_doc_ids_state_keys_and_owners_are_the_raw_hrefs`; `packages/brain_core/files/test_webdav.py`, `test_conformance.py`, `test_golden_hrefs.py`; `test_ingest_cycle.py::...test_sources_off_switches_several_sources_and_nothing_runs` and `eri-brain-ingest/test_parity_tools.py::...test_unset_means_everything_runs`; `test_ingest_eri_files_listing.py` (the native side). |
| Status | covered. |

### Finance

| | |
|---|---|
| Selector | `FINANCE_VIEW_ENABLED` (the module, off), `FINANCE_NATIVE_ENABLED` (the native store, off), per person `FINANCE_NATIVE_USERS` (`*` = everybody) seeding the stored choice `finance.person_setting` = `wrapper` \| `native`; further native parts need their own flag: `FINANCE_PORTFOLIO_ENABLED`, `FINANCE_RAW_ENABLED`, `FINANCE_ASSETS_ENABLED`, `FINANCE_BOOKS_ENABLED`, `FINANCE_ENTITIES_ENABLED`, `FINANCE_SHARES_ENABLED`, `FINANCE_PLAN_ENABLED` and the cash-flow sub-flags. |
| States | wrapper (default) / native / **both per person**: one household can have people on each side. Two traps, documented: once `FINANCE_NATIVE_ENABLED` is on, a person with **no portfolio connector is native automatically**; and the household view keeps its figures in the native store, so it needs the native flag even if everybody stays on the wrapper. |
| Default, new install | everything off; the module is hidden until a portfolio provider is linked or the view flag is set. |
| Default, existing install | wrapper for everybody; every native flag unset. |
| External path covers | the wrapper reads of the portfolio provider (net worth, accounts, allocation, positions, goals), the host's bank-feed table as the cash-flow source, the agent tools, the order-by-mail intake. |
| Evidence | `integrations/portfolio-tracker/server/tests/test_native_view.py::test_native_is_off_unless_its_flag_is_on` and `::test_a_person_with_wealthfolio_stays_on_the_wrapper_unless_listed`; `test_native_setup_routes.py::test_the_flag_off_means_wrapper_and_the_routes_are_not_there`; `test_view_routes.py::test_every_route_is_off_by_default`; `test_portfolio_view_off.py::test_flag_off_ignores_a_source_full_of_data`; `test_portfolio_store_schema.py::test_the_flag_is_off_by_default_and_needs_the_native_flag_too`; `test_plan_cf0.py::test_every_part_is_off_by_default_and_needs_the_cashflow_feature`; `test_assets_routes.py::test_flag_off_means_404_everywhere_and_nothing_new_in_status`; `test_books_c_golden.py::test_flag_off_is_byte_identical_and_whole`; `test_native_agent_surface.py::test_status_for_a_person_in_wrapper_mode_while_native_is_on` (the mix). |
| Status | covered. |

### Mail

| | |
|---|---|
| Selector | ERI Mail (the web client and its worker) is `MAIL_CLIENT_ENABLED`, off; its writes `MAIL_CLIENT_WRITES`; the send kill switch `ERI_MAIL_SEND`; imports `MAIL_IMPORT_ENABLED`; invitations `MAIL_INVITES_ENABLED`; the worker is the compose profile `mail-worker`. The mail connectors (IMAP/SMTP through the CLI, the provider API connectors) are the external path and have no switch: they are the transport. |
| States | external only (default: the assistant's own mailbox, the e-mail card, owner intake, auto-reply, the mail connectors) / native client on, reading and organising the same mailboxes through the same connectors / both (the card keeps sending through the CLI for IMAP/SMTP). |
| Default, new install | client off (`404 mail.disabled`), no worker. |
| Default, existing install | unchanged. `ERI_MAIL_SEND` unset reads as `live` for IMAP/SMTP mailboxes, which is what they did before, and as `off` for a provider-API mailbox, which could not send before. |
| External path covers | card send and undo window, draft cards, auto-reply and intake (their own `MAIL_AUTOREPLY_*` and `MAIL_INTAKE_*` switches), mailbox discovery, attachments from the previous file server, Gmail and Microsoft sign-in connectors. |
| Evidence | `brain-assist/tests/test_mail_client_routes.py` (every route answers `404 mail.disabled` when off), `test_mail_agents.py::test_no_agent_mail_no_screen_and_the_flag_off_is_404`; `test_mail_send_m5.py::test_unset_keeps_the_imap_cards_working_as_before` and `::test_kill_switch_off_unknown_or_unset_stops_every_gmail_entry_point`; `test_mail_card.py`, `test_mail_card_matrix.py`; `test_mail_autoreply_hardening.py`; `test_mail_intake.py`; `test_mail_attach_nextcloud.py`; `test_mail_connectors.py`; `test_mail_worker_compose.py` (the worker is opt-in); `brain-assist/tests/test_instance_ui_settings.py` (the module switch). |
| Status | covered. |

### Brain memory

| | |
|---|---|
| Selector | `MEMORY_READS`, `MEMORY_WRITES`, `MEMORY_EXTRACT`: `sql`/`sql`/`ours` (ERI's own engine) or `mem0` (the previous memory library); `MEMORY_EXTRACT_QUEUE`. |
| States | native engine (default) / library engine, switch by switch (so any mix). Both stores read the same table with the same payload. |
| Default, new install | **native** (`sql`, `sql`, `ours`). |
| Default, existing install | **native too**: this default was changed in place at "step C" (`docs/dev/mem0-replacement.md`), and the operator table still calls it a draft until the owner's go. This is the one default in this audit that is not the previous implementation. The rollback is three variables, documented, and tested. It is reported here rather than changed. |
| External path covers | the library's own add, update, delete, read, search and extraction. |
| Evidence | `eri-brain-api/tests/test_memory_writes.py::test_the_default_is_sql_and_mem0_is_the_rollback` and `::test_the_switch_routes_writes` (the rollback switch); `test_memory_extract.py::test_add_routes_to_ours_only_when_asked`; `test_memory_sql.py` (`MEMORY_READS=mem0`); `test_memory_queue.py`. |
| Status | covered; flagged for the owner (default is native). |

### Notes

| | |
|---|---|
| Selector | the `notes` connector field `backend` = `auto` (default) \| `internal` \| `nextcloud`, per person; it decides **only the first record**, then it is stored and a change in Settings does not move anything (`migration_to` shows the pending move; `assist.notes_migrate` moves, dry run first). |
| States | external notes app / native store, per person; a work space is recorded once like a person. |
| Default, new install | `auto`: ERI's store when no notes app is linked. |
| Default, existing install | `auto` resolves to the linked notes app for anybody who linked one, and the choice is recorded, so nobody is moved. A person who links the app later stays on their own store until they migrate on purpose. |
| External path covers | the full notes contract against the notes app: trash, images, folders, search, the keep-out-of-the-Brain marker. |
| Evidence | `brain-assist/tests/test_notes_contract.py` (every route against both stores); `test_notes_backend.py::test_first_use_records_the_store_of_each_person`, `::test_a_person_recorded_on_nextcloud_is_safe_when_the_registry_blinks`, `::test_a_mem0_without_the_notes_routes_keeps_nextcloud_people_on_nextcloud`, `::test_an_explicit_internal_choice_is_not_followed_onto_a_connector_that_appears`; `test_notes_migrate.py`. |
| Status | covered. |

## Cross-cutting changes of the last days, checked against the rule

| Change | Effect on an install that selected nothing native | Evidence |
|---|---|---|
| `/v1/crm` and `/v1/calendar` became adapters (`pim_client`) | none: each route first does what it always did, and the external branch is the old code, untouched (the diff of `crm.py`, `calendar.py`, `ask.py`, `warm.py` is additive) | the golden oracle above |
| `/v1/pim/*`, `/v1/pim-sync/*`, `/v1/people/*` | `404 pim.api_off` / `503 people.pim_required`; nothing leaves the process | `test_pim_passthrough.py`, `test_people_signals.py`, `test_people_photos.py` |
| Migrations 0033-0040 | add empty `pim` schema and rows, token idle columns (no existing token gets a timeout), Microsoft and second-factor tables; no extension, no role, nothing assumes native data | `packages/brain_core/db/test_pim_migration.py`, `test_token_idle_migration.py` |
| Token work (idle timeout, first-use notice, re-authentication to widen) | idle timeout is opt-in per token; re-authentication starts in `log`; connectors use service tokens | `test_token_lifetime.py`, `shared/authz-golden` |
| Admin secret refused from a public source (`BRAIN_ADMIN_TOKEN_ALLOW_PUBLIC=0`) | **behaviour change for everybody**: a request with the admin secret whose peer or forwarded address is public gets 403. Private, loopback and `100.64.0.0/10` pass, so connectors and Docker networks are not affected. Reported, not changed | `packages/brain_core/auth/test_admin_gate.py` |
| Second factor | `ERI_REQUIRE_2FA` defaults to `off`; nothing is required until a person or the operator sets it | `test_second_factor_api.py::test_default_is_off_and_nothing_is_required` |
| Module table and `GET /v1/capabilities` | decides what the UI shows; see G1 | `test_capabilities.py` |
| MCP token scoping, MCP split compose | additive, opt-in | `docs/dev/mcp-token-model.md` |

## Gaps found, and what was done

| # | Gap | Kind | Action |
|---|---|---|---|
| G1 | `GET /v1/capabilities` set `crm` from the external CRM's own variables or a saved connector only. With `CRM_BACKEND=pim` and no external CRM the Contacts module read as off: the tab and the app section vanished on a **native-only** install. | native-on defect (the external path was fine) | the signal is also true when the backend is `pim`; test in `eri-brain-api/tests/test_capabilities.py` |
| G2 | No end-to-end test of the **HTTP routes** with every native flag off (the golden oracle calls route functions; it cannot see a route that 404s or a middleware that rejects). | test gap | `eri-brain-api/tests/test_external_mode_smoke.py` (contacts, calendar, `/v1/today`, the native-only routes closed, capabilities, an eri-pim call made fatal) |
| G3 | The matrix itself. | doc gap | this page |
| N1 | Memory engine default is native for existing installs. | owner decision | none; listed in the matrix |
| N2 | Admin secret from a public source is refused by default. | behaviour change | none; listed above |

No regression of an external or connector path was found in the changes since 2026-12-19: every change to a file the external
path runs through is either additive behind a flag that is off, or covered by a test that fails if it moves.
