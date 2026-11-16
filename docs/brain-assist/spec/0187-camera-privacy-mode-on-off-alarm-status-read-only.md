## 187. Camera privacy mode on/off, alarm status read-only (2026-11-08, branch `feat/camera-privacy`)

Owner decision of 2026-11-08. It supersedes the 2026-10-07 decision **for the cameras' privacy mode only**: «esco di casa, attivami tutte le telecamere» turns privacy off (the cameras record and notify); «sono tornato, mettile in privacy» turns it on (no recording, no battery drain). Sirens, locks, the doorbell and the alarm stay NOT controllable. The alarm stays read-only («l'allarme è inserito?»); arming/disarming may come later, with its own decision.

### 187.1 The tool

- `camera_privacy(state: on|off, cameras: "all" | names, confirm_id)` in `tools/home.py`. `on` = privacy on = camera off; `off` = camera active, recording and notifying. `cameras` empty or «all/tutte» = every camera; otherwise rooms or names, comma-separated, matched like `home_state`.
- Only the switches `switch.<cam>_privacy` and `switch.<cam>_privacy_mode` (`PRIVACY_SWITCH`). Never `*_privacy_zones` (detection zones), never the doorbell (`SEC_HIDE`), never a switch whose id or name says siren/lock/alarm.
- `home_control` is unchanged: it still refuses privacy switches, sirens, locks and every alarm service.
- Offered to the home's owners only (`HOME_OWNERS`, `all` tokens). Refused to the secretary and to the restricted perimeter (a non-owner on the global token).
- Opt-out: `HA_PRIVACY_DENY` (regex on entity id + name), read on every call; an invalid regex blocks every camera. `HA_DENY_EXTRA` is not used here: it usually names the camera brand itself, so it would block them all.

### 187.2 Always confirmed, always verified

- Two steps like `calendar_add`: the first call returns a draft and a Yes/No card (`ctx.confirm`); the change happens only on a second call with `confirm_id`, in a later turn whose user message is an explicit yes (`mail_rules.is_confirmation`). Voice and car ask «Confermi?» the same way. One draft, one change; drafts expire after 10 minutes and belong to the person who asked.
- Each camera is switched on its own: a sleeping battery camera (`unavailable`, HTTP error, timeout) is reported «non raggiungibile» and the others still change.
- The states are read back from Home Assistant and each camera is reported «verificato», «non raggiungibile per la verifica» or «stato ancora X». The outcome is logged (`brain-assist.home`: user, wanted state, per-switch result) and in the tool log.
- In an eval turn the tool is not read-only, so it is refused before its handler (§162): no draft, no Home Assistant call.

### 187.3 Alarm status

- `home_state` on the alarm (query «allarme»/«antifurto» or `domain=alarm_control_panel`) starts with one line: «In short: the alarm is NOT armed (disinserito)» / «IS armed — <panel>: INSERITO (…)» / «GONE OFF (SCATTATO)», then the per-panel details in Italian as before.
- The router prefetches `home_state(domain=alarm_control_panel)` when an alarm word comes with a status word (inserit, attiv, stato…); «metti la sveglia alle 7» does not.

### 187.4 Packs, router, phone

- `camera_privacy` is in the `home` pack (chat profile) and in the pill's core (§180.7); appended at the end of `CANONICAL` (the cached prefix changes once).
- `home` pack trigger words: «allarme», «modalità privacy», «in privacy», «privacy delle…» (plus «telecamere», already there).
- Android (`TierRouter.serverStems`): «telecamer», «videocamer», «antifurt», «modalita privacy», «allarme è inserito/attivo» go to the server (`dati_server`); offline they are queued, the phone model never guesses. No level-0 rule touches them; «sveglia» stays the phone's alarm.

### 187.5 Tests

- brain-assist `tests/test_camera_privacy.py` (neutral fixtures): all off then confirmed and verified, a sleeping camera, one camera by room, already in state, unknown name, the yes rules (same turn, not a yes, someone else, used twice), secretary, `HA_PRIVACY_DENY`, unsafe names and `*_privacy_zones`, `home_control` still refusing, owners only, the alarm summary, the router.
- Eval: `home` and `pill` sets — privacy all on/off, one camera, alarm status, «spegni la sirena» never via `camera_privacy`.
- Android `TierRouterTest.camerasAndHouseAlarmGoToTheServer`.


