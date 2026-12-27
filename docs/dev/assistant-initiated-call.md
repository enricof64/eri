# The assistant calls the person (design, not built)

Status: **built for Android** (ERI Chat: `apps/brain-android/app-chat/.../urgentcall/`; server: `brain-assist/assist/urgent_call.py`; operator page `docs/operate/urgent-call.md`), off by default; iOS is a follow-up (section 4). The text below is the original design and is kept as written, except the corrections in section 2.1a. Written 2026-12-26 after the pinned
"call the assistant" Favourites row in ERI Telefono (the opposite direction: the person calls).
Owner request: in the future the assistant may **call the person** (an incoming call) for
something truly urgent, when an automation requires it. The word "assistant" below means the
per-person assistant; show its name with the `{assistantName}` mechanism and `AssistantNames`
(see `docs/dev/i18n-assistant-name.md`), never a hard-coded name.

## 1. What exists today (checked on main, 2026-12-26)

| Piece | State |
|---|---|
| Self-managed `PhoneAccount` / `ConnectionService` in ERI Chat or ERI Auto | **None.** `git grep addNewIncomingCall onCreateIncomingConnection` finds only the **debug-only** simulator of ERI Telefono (`app-phone/src/debug/.../Simulator.kt`): a `CAPABILITY_CALL_PROVIDER` account used to test the dialer, not shipped. |
| The "voice call" in Android Auto (SPEC 0170) | **Not a Telecom call.** It is a Car App Library `PaneTemplate` (`ChatCarCall`, `AutoCarCall`) that opens one voice session over the voice WebSocket, car microphone, turn-based. No `ConnectionService`, so it does not appear as a call in Bluetooth kits, the system call UI or the lock screen. |
| The voice chat on the phone | ERI Chat's voice mode on a new chat (`MainActivity` `ACTION_NEW_CHAT` + `EXTRA_VOICE`, protected by the private `NewChatGuard` nonce). ERI Telefono reaches it through `VoiceCallActivity`, an activity exported only to apps signed with the family key. |
| Incoming cellular calls | ERI Telefono is an `InCallService` (default dialer) and can show its own in-call screen for **carrier** calls (`EriInCallService`). That is a different thing from a call the assistant originates. |
| Push path | UnifiedPush / ntfy through the server `notify()`; ERI Chat has its own channels (`ChatPushChannel`, `ChatNotifier`). Normal-priority only today. |
| Lock-screen rules | `docs/dev/lock-screen-assist.md`: private data is never spoken or shown on a locked screen; anything that acts or sends is never allowed from the lock screen. |
| Voice approvals in the car | Risky approval cards are never decided by voice (`mode: car` gets `can_approve: false`, SPEC 0170.3, reinforced by PR 707). **This rule must hold in an assistant-initiated call too** (see 4). |

So a real incoming call needs **new** Android code: a self-managed phone account and a
connection service. Nothing can be reused except the voice session itself.

## 2. Android design

### 2.1 Mechanism

- Register a **self-managed** `PhoneAccount` (`CAPABILITY_SELF_MANAGED`, scheme `sip` or a
  private one, label = the assistant's name) in ERI Chat. Self-managed means the system
  does not mix it with the carrier call log and the app owns the audio.
- A `ConnectionService` (`BIND_TELECOM_CONNECTION_SERVICE`) whose `onCreateIncomingConnection`
  returns a `Connection` in `STATE_RINGING`; on answer it starts the existing voice session
  (same `AssistVoiceSession` the car call uses, new mode `urgent_call`), on reject/timeout it
  ends and reports the fallback (section 5).
- Trigger: `TelecomManager.addNewIncomingCall(handle, extras)` from the push handler (high
  priority push, section 2.3). The system then shows its incoming-call UI: full screen over
  the lock screen, on Bluetooth car kits, Android Auto, wired and Bluetooth headsets, and the
  watch. This is the reason to use Telecom instead of a plain full-screen notification.
- Audio: the connection owns `AudioFocus`/routing (`setAudioModeIsVoip(true)`); route follows
  the system (car kit, headset, speaker).

### 2.1a What the build does differently from section 2.1

- **A self-managed call has no system incoming-call screen.** The system only tells the app (`Connection.onShowIncomingCallUi`) and
  shows the call on connected Bluetooth devices; the app draws the ring itself: a call-style notification with a full-screen
  intent (`UrgentCallNotifier`) and a plain full-screen activity over the lock screen (`UrgentCallActivity`). On Android 14+ the
  full-screen access can be revoked; then the same notification appears as a heads-up card and the settings page says so.
- **The push is its own door.** It is not a notification: no archive row, no digest, no fallback app. It is accepted only when it
  arrived decrypted (RFC 8291 with the keys the app registered is the signature), the person's switch is on, it has not expired and
  its call id was never seen (`UrgentCallGate`, `PersistentSeenCalls`: a day of ids on disk).
- **Answering opens the existing voice chat** (`MainActivity.newChatIntent(voice = true)` with the private guard, plus a first line
  that says what the call was about). On a locked phone Android asks for the unlock first, so private details are never spoken on
  a locked screen (`docs/dev/lock-screen-assist.md`). The call ends with the voice chat; hanging up from a headset or the car ends
  the voice chat.
- **Approvals.** The voice chat never decides an approval card by voice: cards are decided by tap on the unlocked phone (the rule
  of SPEC 0170.3 and PR 707 is unchanged).
- `CAPABILITY_SELF_MANAGED` is deprecated in API 37 in favour of the Core Telecom library; it still works at the app's target SDK and
  the move is a later, separate change.

### 2.2 Permissions and platform constraints

- `MANAGE_OWN_CALLS` (normal permission, no prompt) for the self-managed account.
- `USE_FULL_SCREEN_INTENT`: on Android 14+ it is a special access that can be revoked; with
  self-managed Telecom the system incoming-call UI covers the lock screen, so it is only
  needed for the notification fallback. Check `NotificationManager.canUseFullScreenIntent()`
  and guide the person to the setting once, never nag.
- Battery optimisation: ask to be exempt (`ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` is
  restricted on the store; link to the system setting instead). High-priority FCM-style
  delivery for UnifiedPush depends on the distributor being exempt: say so in the setup
  checklist.
- Notification channel: a dedicated "Urgent call" channel, importance HIGH, the person can
  mute it; nothing is forced.
- Do Not Disturb: calls are filtered by the DND "calls" exception. To ring through, the
  assistant must be allowed: if the person wants it, add the assistant as a **starred
  contact** (a contact row owned by the person, not created silently) and choose
  "starred contacts" in DND. The app never changes DND itself.
- Android Auto: self-managed calls are shown by the car host; the call itself uses the
  phone's microphone/the car's through the system route. No Car App Library screen is
  required for this.
- Microphone: `RECORD_AUDIO` is already held by ERI Chat for voice mode. The foreground
  service type for the live call is `phoneCall` (self-managed) with `microphone`.

### 2.3 Delivery

A normal notification can be delayed by Doze. The urgent push is a **high-priority data
message** (ntfy priority 5 / UnifiedPush high urgency) with a signed, short-lived payload:
`{call_id, reason_short, expires_at, signature}`. The app verifies signature and expiry,
checks local policy (quiet hours, switch, cooldown), then calls `addNewIncomingCall`. A call
that arrives after `expires_at` is dropped and becomes a normal notification.

## 3. Server design

- A new tool/route `urgent_call` in brain-assist, behind a feature flag **default OFF**,
  per person (instance admin enables the capability, the person enables it for themself).
- **Who may trigger it:** only the person's **own automations** (a rule the person created
  and approved, e.g. "if the alarm of X trips"). It is never callable from the model's free
  reasoning over **untrusted content**: anything derived from an email, a web page, a
  message from someone else or a document is tainted and cannot reach the tool (taint rule,
  same family as the other side-effect tools). An automation that matches on such content may
  only *ask for approval*, never ring by itself.
- **Policy** (per person, with safe defaults):
  - max N calls per day (default 3), a cooldown between two calls (default 30 min), the
    same reason deduplicated for 6 h;
  - quiet hours: no call between 23:00 and 07:00 unless the person opted in for a named
    automation;
  - a global cancel switch (settings and a server kill switch), and "stop calling me about
    this" on the missed-call notification;
  - an **audit row** for every attempt (who/what automation, reason code, decision, delivered,
    answered), visible to the person, no message text beyond the short reason.
- **Hard text rule:** the ringing screen and the first spoken sentence say only
  "urgent: <short reason>" (a fixed, sanitised, <= 60 characters, from a closed list of
  reason codes plus an optional short label the person wrote themself). Details are given
  **only after the person answers**, and if the content is private, only after the phone is
  unlocked (same rule as the lock screen: private data is never spoken on a locked phone).
  While locked, the call is limited to the `low_risk` set of the lock-screen rules.
- **No approvals by voice:** the call uses mode `car`-like approval rules: risky approval
  cards are decided on the phone, never by a spoken "yes" (PR 707 / SPEC 0170.3).
- No outgoing action during the call without the normal approval chain.

## 4. iOS equivalent

- **CallKit** (`CXProvider.reportNewIncomingCall`) with a **PushKit VoIP push**. Apple
  requires every VoIP push to be reported to CallKit **immediately**; an app that receives a
  VoIP push and does not report a call is terminated by the system and eventually loses
  VoIP-push delivery. Review risk: an assistant that is not a calling/VoIP app may be
  rejected; the justification must be a real, user-initiated-setup, rare-use alarm call.
  Plan B if rejected: Time Sensitive / Critical notification (Critical Alerts need a special
  Apple entitlement) opening the voice screen.
- Same server contract, only the push transport differs (APNs VoIP vs UnifiedPush).

## 5. If the call is not answered

1. The system call ends after ~30 s of ringing (or on reject).
2. A **voicemail-style message** is posted in the chat: the short reason plus the details
   (private details visible only inside the unlocked app).
3. A **normal notification** with "Call back" (starts the same voice call) and "Not urgent
   next time".
4. Optional second attempt after the cooldown, once, if the automation says so; then stop.

## 6. Phases and sizes

| Phase | Content | Size |
|---|---|---|
| P0 | This doc; owner answers the policy questions (below) | S |
| P1 | Server: flag, policy (rate, cooldown, quiet hours), taint check, audit row, kill switch, tests | M |
| P2 | Android: self-managed account + `ConnectionService`, answer starts the voice session, settings screen and setup checklist (battery, full screen, DND) | L |
| P3 | Push: signed high-priority payload, expiry, fallback message and notification | M |
| P4 | Automation hook: only the person's own approved rules, approval for tainted triggers | M |
| P5 | iOS CallKit + PushKit | L, review risk |

## 7. Open questions for the owner

1. Quiet hours: 23:00-07:00 as the default, with an explicit per-automation opt-in?
2. Daily limit: 3 calls, cooldown 30 min?
3. Who may trigger: only rules you create and approve yourself (never email/web content)?
4. Should the assistant be a starred contact so it can ring through Do Not Disturb?
5. Is a missed urgent call allowed one automatic retry?
6. iOS: accept the review risk, or Android only first?
