# Assistant on the lock screen: what is allowed

Surface: `AssistLockActivity` (shown over the keyguard when the side key / assist gesture
is used on a locked phone). Classifier: `KeyguardAssist.classify` (`core:assist`, commonMain,
unit tested in `KeyguardAssistTest`). Server-assisted answers: `LockedRouting` / SPEC §850.5.

**The one rule that does not move:** private data is never spoken or shown on a locked
screen. Whoever holds a locked phone is not necessarily its owner. Everything below stays
inside that rule; when in doubt the turn asks to unlock.

## What a locked-screen turn may do

| Turn | Examples | Locked? | How it is answered |
|---|---|---|---|
| Small talk (closed list, IT/EN/FR) | "ciao", "come stai", "grazie", "a dopo" | allowed | fixed reply on the phone, works offline |
| Time and date | "che ore sono", "what day is it" | allowed | phone clock |
| Weather of today | "che tempo fa" | allowed | no place name is spoken or shown |
| Timer, alarm | "metti un timer di 5 minuti", "svegliami alle 7" | allowed | on-device rule |
| Flashlight | "accendi la torcia", "lumos" | allowed | on-device rule, low risk tool |
| Volume, media controls | "alza il volume", "metti in pausa" | allowed | on-device rule, low risk tool |
| General question, no sign of personal data | "quanto e alta la Torre Eiffel" | allowed, no voice proof needed | server `POST /v1/app/locked-general`: fixed read-only tool set `low_risk` (web search, read url, weather), prompt variant `locked` with no persona, no owner name, no Brain data; the caller cannot widen it. No network or an older server = unlock prompt |
| Same, owner's voice recognised and "Da bloccato" on (SPEC 850.5) | any open question, also "personal" reads if that switch is on | allowed | server `POST /v1/app/locked-ask` with the categories the person allowed |
| Personal data question | agenda, memories, documents, mail, messages, contacts, money, files, home, photos, "my ..." | **never without unlock** (the owner's voice plus the separate "personal" switch may read calendar, tasks, contacts, memories, read only) | unlock prompt that says why, then the same question continues |
| Phone action beyond the list above | open an app, navigate, call, text, do not disturb, anything that sends or changes | **needs unlock** | unlock prompt that says why, then the same question continues |
| Anything that acts or sends (mail, messages, payments, calls, deleting, home or door control) | | **never from the lock screen**, no setting allows it | |

## What the assistant says when it needs the unlock

The reply says why (personal data / action on the phone / cannot answer from the lock
screen) and that the question continues after unlocking. The panel then asks the system to
dismiss the keyguard; when the phone is unlocked the full assistant opens with the same
question (hand-over, no second asking). Wording is name-agnostic and gender-neutral, so it
holds for any assistant name (see `i18n-assistant-name.md`).

## How the classifier decides

1. Empty or only courtesy words: not understood.
2. Closed whole-phrase lists: time, date, weather, small talk.
3. On-device L0 rules (`LocalRules`): allowed only for `KeyguardAssist.SAFE_RULES`
   (`timer`, `alarm`, `flashlight`, `flashlight_spell`, `volume`, `media`); any other rule
   is `azione:<rule>` and needs the unlock.
4. Anything else is an open question: `personale` if it shows a sign of personal data
   (`privateMarkers`: possessives, calendar, mail, money, home, people, files...), otherwise
   `generale`. Both ask to unlock unless the server route above applies. Markers are
   whole-word and deliberately eager: a false "personal" only costs an unlock.

## Voice

The spoken reply uses the same voice chain as the rest of the app (`OfflineVoice.ttsChain`:
the downloaded on-device voice first, the system voice last) through `LocalSpeaker`.

## The assistant's urgent call on a locked phone

An urgent call the assistant starts (`docs/dev/assistant-initiated-call.md`, `docs/operate/urgent-call.md`) rings over the lock
screen and shows only the assistant's name and the short reason the server sent (a closed, private-detail-free line, at most 80
characters). Answering opens the voice chat, which asks for the unlock first: nothing private is spoken while the phone is
locked, and nothing that acts or sends is allowed from the lock screen (the rules above are unchanged).
