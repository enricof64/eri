# Android Auto: ERI Chat in the car

Back to the [README](../README.md).

## Car: ERI Chat only (SPEC §170, §172, §179)

Since 2026-11-08 (SPEC §179) there is **a single ERI in Android Auto: ERI Chat**.
ERI Brain no longer has its own car app (`EriCarAppService`, P6) nor the chat
in car notifications (`CarChat`): two ERIs in the car launcher
caused confusion. In ERI Brain's Profiles sheet one row remains: "Android Auto:
use ERI Chat". Shortcuts and the installation check have been ported
to ERI Chat (SPEC §183, below); the chat in car notifications has not (choice:
in the car you tap the orb and talk).

Common logic in `core/assist/…/assist/car/` (voice yes/no, navigation
intent, microphone frames, ERI Chat's call); common Android in
`core/assist/src/androidMain/…/assist/car/` (`CarMicCapture`, audio focus,
voice confirmation), used by ERI Chat (`app-chat/…/chat/car/`, `ChatCarAppService`).
Log: `adb logcat -s BrainCar`.

**Why ERI Chat may not appear in Android Auto.** Android Auto shows the apps
of the Car App Library only if installed from a trusted source (Google Play,
also Internal App Sharing / Internal test track). Android Auto's developer option
**Unknown sources** applies only to media apps, messaging notifications and apps
from a stop, **not** to template apps like ERI Chat
([documentation](https://developer.android.com/training/cars/testing#unknown-sources)).
Android Auto looks at who *started* the installation: `pm install -i
com.android.vending` is not enough. An installation via Shizuku that opens
the session on behalf of Play works:

1. Shizuku active; in Obtainium → Settings turn on **"Use Shizuku or
   Sui to install"** and, in ERI Chat's app options, **"Set Google
   Play as the installation source (if using Shizuku or Root)"**
   (`shizukuPretendToBeGooglePlay`). Use Shizuku, not Root: the Root installer
   uses `pm install -i`, which is not enough.
2. Reinstall/update ERI Chat from Obtainium (same signature: no uninstall).
3. In Android Auto: developer options → *Unknown sources* on,
   then disconnect/reconnect the car (or stop Android Auto) and check
   *Customize launcher*.

Every update must go through the same installer, otherwise the origin
goes back to "not Play".

**Steering-wheel voice key / "Hey Google".** They stay with Gemini (formerly Google
Assistant): Android Auto does not allow replacing them with a third-party
VoiceInteractionService. ERI Chat opens from the car launcher and you talk by tapping
"Talk to ERI".

### ERI Chat in the car: the call with the orb (SPEC §170)

In Android Auto open **ERI Chat** and tap **"Talk to ERI"**: a continuous
voice conversation starts, the same as the phone's voice mode
(Assist WebSocket, `client: chat`, `mode: car`), with the car's microphone
(CarAudioRecord) and ERI's voice from the speakers on the "voice guidance" channel (music
stops while it listens, ducks while ERI talks). Turn-based: ERI talks, then listens again by itself; no barge-in (it is not
guaranteed the car removes the echo of ERI's voice), it is interrupted by tapping
"Talk to ERI" again. It ends with **"End"** or by saying "stop" / "bye ERI". The
conversation stays in ERI Chat's history.

Screen: a `PaneTemplate` with the large orb v2 (one image per state:
`res/drawable-nodpi/car_orb_*.png`, drawn by `app-chat/tools/render_car_orbs.py`
with the same recipe as `EriOrb`), two fixed-title rows ("ERI" with the state,
"Last exchange") and the "Talk to ERI" / "End" buttons. Updates do not
consume the host's five steps (same title, same rows). Approvals
requested by ERI are read aloud and you answer "yes"/"no"
(or "Approve"/"Deny" on the screen). It needs a host with car API ≥ 5
(any recent Android Auto). To see it in the car launcher the
"from Play" installation procedure above applies.

### ERI Chat in the car does things on the phone (SPEC §172)

In the call with the orb ERI uses the phone tools of ERI Brain's pill
(same code, in `core/assist` `assist.device`): phoning
(on the car's hands-free, ERI stays paused while you phone and then listens again),
sending SMS, reading messages (recent notifications: sender and text, voice only),
navigating (on the car screen, Waze if you ask), music
(play/pause/next), volume, timer (announced in the car when it ends), the phone's contacts and
calendar. Calls, SMS and new events first ask
"Confirm?" by voice (with "Confirm"/"Cancel" on the screen); the rest starts
at once. Once only, on the phone: **ERI Chat → Settings → ERI in the car
→ "Enable ERI in the car"** (microphone, phone, SMS, contacts, calendar,
notification access; plus the home and work addresses). If something is missing
ERI says so in the car and the call continues.

Trying it in the car (or on the Desktop Head Unit):

1. On the phone, Settings → ERI in the car: everything "Active", home set.
2. In the car open ERI Chat → "Talk to ERI".
3. "What appointments do I have today?" → answers by voice, no confirmation.
4. "Read me my messages" → sender and text by voice, only a short line on the screen.
5. "Write to <contact> that I'll arrive in 10 minutes" → "Sending to …: I'll arrive in 10 minutes. Confirm?" → "yes" → SMS sent; repeat with "no" → nothing.
6. "Call <contact>" → "Calling …. Confirm?" → "yes" → the call starts on the hands-free, the "ERI" screen says "In call · I'll resume when it ends"; hang up → after ~2 s ERI listens again.
7. "Take me home" → navigation opens on the car. Return to ERI Chat from the car launcher: the call with ERI must still be alive (orb, "Last exchange"). If it is not, note it: it is the limit to verify (§172.5).
8. "Play music" / "lower the volume" / "1 minute timer" → starts at once; after a minute ERI says "The timer has finished".
9. Remove a permission (e.g. Contacts) and ask "call Anna" → ERI says to enable it in ERI in the car, without asking for confirmation.

(The phrases above are Italian voice commands in the original test; the app understands it/fr/en.)

### ERI Chat in the car: shortcuts and installation (SPEC §183)

In the car the main action remains one: **tap the orb / "Talk to ERI"** and
talk (the call above). The chat in ERI Brain's messaging notifications
has **not** been brought back, by choice.

**Shortcuts, secondary** (`app-chat/…/chat/car/CarQuickScreen.kt`). The call's
`PaneTemplate` stays identical (orb, rows, "Talk to ERI"
primary, "End"): its rows are not tappable and it already has the two permitted
buttons. In the top bar there is only **"Shortcuts"**, which opens a
`ListTemplate` (car API 1) with "Take me home" (navigation to "home"
on the car), "Music" (play/pause, run on the phone without a model) and "Read
my messages" (asked to ERI in the call, which opens if needed). A tap executes
and returns to the call.

**Will Android Auto show the app?** (`CarInstallSource.kt`). In Settings → ERI in the
car the "Android Auto" card says whether the installation was started by Google Play
(then ERI Chat is in the car launcher) or by whom else, and how to fix it:
Obtainium with Shizuku and "Set Google Play as the installation source".

Trying it in the car (or DHU): Shortcuts → Music → the music pauses/resumes and you
go back to the orb; Shortcuts → Read my messages → ERI says them by voice.
