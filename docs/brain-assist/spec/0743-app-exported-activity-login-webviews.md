## 743. App: exported activity nonce, login screen FLAG_SECURE, WebView host allowlist (audit 2026-11-29) (2026-11-29, branch `sec/s5-app`)

Audit 2026-11-29, findings 6.2, 6.3 (login part) and 6.4. Not done on purpose: no FLAG_SECURE on the temporary chat (owner's
decision, 713.5), no IME «no personalised learning» (separate), `data_extraction_rules` unchanged.

### 743.1 Contract

- ERI Chat: `MainActivity` stays exported, but `ACTION_NEW_CHAT` (new chat, agent, profile, voice mode) is honoured only with
  `EXTRA_NONCE` equal to a per-install secret in the app's private preferences (`NewChatGuard`). Intents built by `newChatIntent`
  (widgets, dynamic shortcuts) carry it; an intent from another app is ignored. Old widgets/shortcuts keep working only after
  they are redrawn by the updated app (a stale PendingIntent without the secret does nothing until then).
- ERI Messaggi: the Instagram login screen sets `FLAG_SECURE` while shown (no screenshot, no recents snapshot). The sign-in WebViews
  (Instagram, Google Messages relink) load only `https` URLs without user info on the site's own hosts (Instagram: instagram.com and
  facebook.com for «Continue with Facebook»; Google: google.com), for the first URL and (Instagram) every navigation; file and
  content access are off.

### 743.2 Tests and what is verified

JVM unit tests `NewChatGuardTest` (app-chat) and `LoginUrlPolicyTest` (app-messaggi: accepted hosts, look-alikes, user info, http,
ports, javascript/file schemes). NOT verified here: compilation and the tests (no Gradle build on this host: left to the CI), the
behaviour on a device (widget voice start, FLAG_SECURE, the Facebook hand-over).
