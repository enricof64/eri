# i18n: the assistant's name in the catalogs

Decision (owner, 2026-12-25): **ERI** stays the fixed name of the platform and
of its modules (ERI Brain, ERI Mail, ERI Finance, ERI Code, ERI Chat, ERI Note,
ERI Task, ERI Files, ERI CLI, ...). The **assistant** (the conversational agent)
has a per-user name, resolved by the server (`/v1/me` -> `assistant_name`, order:
user, instance setting, `ERI`). Every string in which the assistant is the speaker
or the actor must therefore use the name placeholder instead of the literal word.

## The convention

| Surface | Placeholder | Source of the value |
|---|---|---|
| Web catalogs (`i18n/src/<lang>/web.json`, `errors.json`) | `{assistantName}` (ICU argument, same name in every language) | `t()` fills it from `setAssistantName()` (`eri-brain-dashboard/js/i18n.js`). `i18n.js` asks `/assist/v1/me` itself, in parallel with the catalog, so the first render of every page already has the name (failure or sign-in pages keep `ERI`); `app.js` and the chat page boot call `setAssistantName()` again after a rename. An explicit `assistantName` var still wins |
| Android `values*/strings.xml` (owned by the Android work) | the generator output for the same argument, `%1$s` when the pipeline renders ICU to Android format | resolved name from `/v1/me`, build fallback |
| iOS strings | `%@` / String(format:) positional argument `%1$@`, same catalog argument | same |
| Notification and backend texts | the same `{assistantName}` argument, filled by the code that sends them | per-recipient name |

Rules for writers and translators:

1. **Speaker voice -> `{assistantName}`.** "ERI is thinking", "Ask ERI", "ERI's
   weekly review", "lets ERI answer weather questions", "Hand back to ERI".
2. **Software, platform and module names stay `ERI`**: `ERI Brain`, `ERI Code`,
   `ERI apps`, `the ERI CLI`, `authorize ERI on GitHub`, `this ERI` (an installation),
   `Welcome to ERI`, the fixed wake word `Hey ERI`. The list is the manifest below.
3. A key is **speaker voice** when ERI is someone who talks, reads, decides,
   proposes, asks, answers, remembers or works for the user (including proactive
   and background work, mail and WhatsApp auto-replies, notifications). It is
   **platform** when ERI is the software or its identity at a third party (OAuth
   app, MCP client, sign-in entry, data location, rule engines, sync retries).
4. **Wording must be name-agnostic and gender-neutral** in every language. The
   name can be any allowed string, so write around it:
   - Italian/French/Spanish/German: no elision with the name (`di {assistantName}`,
     never `d'{assistantName}`; `Chiedi a {assistantName}`), no agreement that
     depends on the assistant's gender (not `da sola`, `pronta`, `sicuro`: use
     `in autonomia`, `certezza`, a noun phrase), no `gli`/`le` for the assistant
     (`quello che dici a {assistantName}`), and `l'assistente` for the role.
   - The web runtime does not process ICU apostrophe escapes (it substitutes
     `{name}`), so avoid an apostrophe directly before a placeholder (`l'{x}`);
     `{assistantName}'s` (apostrophe after) is fine. In the catalogs `''` is the
     ICU literal apostrophe if ever needed.
5. **Weblate rule**: replacing `ERI` with `{assistantName}` is a wording change,
   the meaning is the same, so the key is kept (translations stay valid after the
   same edit in each language). A change of meaning mints a NEW key as usual.
6. `t()` returns plain text. The name is cleaned (letters, marks, digits, space,
   hyphen, apostrophes, at most 40 characters) and wrapped in bidi isolates when it
   is not the default; in HTML context keep `escHtml(t(...))`.

## How it is enforced (`node scripts/i18n-check.mjs`)

`i18n/assistant-name.json` holds the tags:

- `speakerKeys`: keys in speaker voice. They must carry `{assistantName}` in
  **every** language and no bare `ERI`.
- `platformKeys`: keys where a bare `ERI` is deliberate (the list below).
- `modulePatterns`: regexes masked before looking for a bare `ERI` (product and
  module names: `ERI Code`, `app ERI`, `CLI di ERI`, ...).

Hard errors: a speaker key without the placeholder or with a bare `ERI`
(`speaker-voice`); a key that uses `{assistantName}` without being tagged
(`speaker-untagged`); any other key with a bare `ERI` that is not in
`platformKeys` (`bare-eri`: decide, then convert the key or list it). Keys not yet
converted are grandfathered in `i18n/baseline.json` and the baseline only shrinks.
New key = decide on the spot; there is no third option.

## Status

| Area | Speaker keys | Converted |
|---|---|---|
| A. Chat, dock, voice, work, push, projects, memories, today | 110 | 110 |
| B. Settings (Sistema, settings2) | 47 | 47 |
| C. Mail, finance, connectors | 45 | 45 |
| **Total** | **202** | **202** |

All 121 platform keys are tagged. Keys with a bare `ERI` in the catalogs before the work: 473 (322 after masking module names: 202 speaker + 120 platform).

## Platform keys (bare ERI kept on purpose)

### Other deliberate uses of the software name (see the list)

20 keys

- `connector.notes.unlocks`
- `tab.chat.hub.badge_bundled`
- `tab.chat.hub.lead`
- `tab.chat.studio.imp.version`
- `tab.chat.studio.notes.tampered`
- `tab.files.links_note`
- `tab.oggi.welcome.title`
- `tab.sistema.features.intro`
- `tab.sistema.importai.problem.unsupported_version`
- `tab.sistema.instance.help.model_label`
- `tab.sistema.mail.remove_confirm`
- `tab.sistema.mail.test_ok`
- `tab.sistema.safety.locked.intro`
- `tab.sistema.svc.test_incomplete`
- `voice.err.insecure`
- `webpush.err.rejected`
- `webpush.err.server`
- `webpush.state.blocked`
- `webpush.state.insecure`
- `webpush.state.server_off`

### Third-party app identity (OAuth / consent / MCP registration): ERI is the name of the app registered at GitHub, Google, Microsoft or a remote MCP provider

41 keys

- `error.google.no_refresh_token`
- `error.google.scope_missing`
- `error.microsoft.admin_consent_required`
- `error.microsoft.app_not_in_tenant`
- `error.microsoft.blocked_by_policy`
- `error.microsoft.write_not_granted`
- `mail.app.ms.intro`
- `mail.app.ms.work_note`
- `tab.chat.mcp.oauth.add_hint`
- `tab.chat.mcp.oauth.client_hint`
- `tab.chat.mcp.oauth.err.blocked`
- `tab.chat.mcp.oauth.err.client_required`
- `tab.chat.mcp.oauth.err.registration_failed`
- `tab.sistema.github.dialog.done`
- `tab.sistema.github.dialog.waiting`
- `tab.sistema.github.disconnect_confirm`
- `tab.sistema.github.revoke_hint`
- `tab.sistema.google.changes_allow`
- `tab.sistema.google.changes_missing`
- `tab.sistema.google.changes_off`
- `tab.sistema.google.changes_on`
- `tab.sistema.google.changes_stopped`
- `tab.sistema.google.changes_title`
- `tab.sistema.google.drive.allow`
- `tab.sistema.google.drive.allow_again`
- `tab.sistema.google.drive.intro`
- `tab.sistema.google.drive.read_only`
- `tab.sistema.google.intro`
- `tab.sistema.google.mode_readonly_set`
- `tab.sistema.google.state_reauth`
- `tab.sistema.mail.google_allow`
- `tab.sistema.mail.google_allow_again`
- `tab.sistema.mail.google_disconnect_note`
- `tab.sistema.mail.google_feat_mail_on`
- `tab.sistema.mail.google_intro`
- `tab.sistema.mail.google_prefer_note`
- `tab.sistema.mail.google_stopped_note`
- `tab.sistema.mail.google_tick_note`
- `tab.sistema.mail.google_twin_note`
- `tab.sistema.paid.err.litellm_admin`
- `tab.sistema.paid.health.key_denied`

### System actor, not a conversational one: sync retries, bank rate limits, computed figures, rule engines

23 keys

- `finance.as.attach.body`
- `finance.conn.err.ledger_unavailable`
- `finance.conn.err.provider_error`
- `finance.conn.err.rate_limited`
- `finance.conn.err.raw_ledger`
- `finance.conn.pause.blocked`
- `finance.conn.pause.external_consumer`
- `finance.conn.pause.rate_limited`
- `finance.conn.why.blocked`
- `finance.conn.why.rate_limited`
- `finance.data.link.body`
- `finance.data.wait.body`
- `finance.en.f.person`
- `finance.en.holder.eri_member`
- `finance.en.invite`
- `finance.perf.computed`
- `finance.perf.provider`
- `finance.plan.tr.by_engine`
- `finance.roles.pairs.auto_h`
- `finance.roles.pairs.sub`
- `mail.app.health.gaps`
- `mail.app.health.other`
- `mail.app.health.stale`

### Calendar sync and mail data location: `ERI calendar`, `into ERI`, `rule runs in ERI`, what ERI stores (the software and its data, not the assistant)

31 keys

- `mail.app.import.confirm_dialog`
- `mail.app.import.intro`
- `mail.app.rule.target.eri`
- `mail.app.set.file_delete_confirm`
- `mail.app.soon.vacation.body`
- `tab.posta.assist.error.scope_needed`
- `tab.posta.assist.error.write_disabled`
- `tab.posta.assist.error.write_unsupported`
- `tab.posta.copy.delete`
- `tab.posta.copy.mode`
- `tab.posta.copy.plan.deletes`
- `tab.posta.org.error.scope_needed`
- `tab.posta.org.error.write_disabled`
- `tab.posta.org.error.write_unsupported`
- `tab.posta.org.why.operator`
- `tab.posta.rules.compile.cannot`
- `tab.posta.rules.compile.hint`
- `tab.posta.rules.depth_connect`
- `tab.posta.rules.error.rule_import`
- `tab.posta.rules.local_hint`
- `tab.posta.rules.target.eri`
- `tab.sistema.calsync.add_local`
- `tab.sistema.calsync.add_note`
- `tab.sistema.calsync.direction.read`
- `tab.sistema.calsync.direction.write`
- `tab.sistema.calsync.intro`
- `tab.sistema.calsync.refused.sync_calendar_not_writable`
- `tab.sistema.calsync.refused.sync_no_calendar`
- `tab.sistema.calsync.state.preview`
- `tab.sistema.calsync.state.read`
- `tab.sistema.calsync.state.write`

### Fixed wake word and platform sign-in: `Hey ERI` / `Ehi ERI` stay until a custom keyword is enrolled; the desktop and authenticator entries carry the software name

6 keys

- `secondfactor.intro`
- `secondfactor.qr_alt`
- `tab.sistema.appset.wake.ehi-eri`
- `tab.sistema.appset.wake.eri`
- `tab.sistema.appset.wake.label`
- `tab.sistema.appset.wake.note`

## Speaker keys

The explicit list is `speakerKeys` in `i18n/assistant-name.json` (one key per
line, in catalog order), so a reviewer can diff it. Notable families: chat quick
states and dock (`chatpage.*`, `dock.*`, `topbar.*`), the work/ticket agent
(`work.eri.*`), push texts (`webpush.push.*`), the chat studio (`tab.chat.studio.*`),
proactive, context and weekly review settings (`tab.sistema.*`), mail and finance
assistant notes (`mail.app.*`, `finance.cash.*`, `finance.plan.*`).

## Not in this work

Android `values*/strings.xml` and iOS strings (other owners): use the same
classification and the placeholder column above. The system prompt, notification
senders and wake word are separate work items of the assistant-name project.
