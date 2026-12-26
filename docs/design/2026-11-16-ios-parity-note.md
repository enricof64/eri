# ERI Note: iOS vs Android parity audit (2026-11-16)

Status: **audit, point in time (2026-11-16)**. The iOS ERI Note has moved on since; re-derive the gaps from the code before relying on this list.

Android reference: `apps/brain-android/app-notes` (NotesHome, NoteEditor, NotesTrash, SettingsScreen, widget) plus the shared
`:core:notes`. The iOS app (`:app-ios-note`) runs only the *simplified* shared screens `core/notes/.../ui/NotesApp.kt`
(written for the first iOS cut); the rich Android screens live in `app-notes` and use Android APIs (R.string, java.time,
Activity results), so they were never shared. Baseline iOS screenshots: iPhone 17 Pro simulator, fixture data.

## The `##` question (settled)

In the iOS editor a heading line shows a grey `##` before «Packing». **Android does exactly the same**: both editors use the
same shared `MarkdownLite` (`NoteBodyEditor.kt`), a `VisualTransformation` with identity offsets: heading lines are larger
and semibold, the `#` marks stay visible, dimmed to `t3` (same for `**` and backticks). Nothing is hidden while the cursor
is in the line, and there is no rendered-heading mode while editing; the rendered view is the separate *Preview*
toggle (⋮ menu). So iOS already matches; no change needed. (Preview is a real gap: see G5.)

## Gap table

| # | Feature | Android (file) | iOS now | Effort | How |
|---|---------|----------------|---------|--------|-----|
| G1 | List header: ☰ and ⚙ top bar, folder title, «N notes · synced» line | NotesHome.kt `NoteListScreen` | big "ERI Note" title, mono sync line | M | common |
| G2 | List grouped by period (THIS WEEK, month, month+year) | NoteGroups.kt (java.time) | flat | M | common (kotlinx-datetime) |
| G3 | Note card v2: radius 20, amber star, folder mini-chip, checklist progress chip `2/4`, conflict chip (rose), not-synced cloud icon, localized date | NotesHome.kt `NoteCard` | plain card, grey star, mono meta | M | common |
| G4 | Drawer: all / favourites / folders (nested) / trash / new folder / settings with sync dot; replaces chips | NotesHome.kt `NotesDrawer` | folder chips row | M | common (ModalNavigationDrawer) |
| G5 | Editor top bar: back, amber star, share, ⋮ menu (Preview/Edit, Ask ERI, Remind, Move folder, Delete); meta row (folder chip, date, save state); rose conflict banner; Preview mode (rendered Markdown, tappable checkboxes) | NoteEditor.kt `NoteEditorContent` | back, star, trash, save text | M | common; share needs UIKit (iosMain) |
| G6 | Folder dialog (move to / new folder with `/` nesting), snackbar «conflicts made», clear-search button, empty state with icon | NotesHome.kt | missing | S | common |
| G7 | Trash («Cestino»): list, restore, purge, empty | NotesTrash.kt (VM already depends only on common code) | missing | M | common |
| G8 | Settings: theme, text size, ERI on/off, sync status/«sync now», sync model text, account | SettingsScreen.kt | missing | M | common + prefs in iosMain |
| G9 | Pill extras: image, drawing, mic dictation, ERI orb + «Ask ERI» popup (summarise, tasks, remember) | NoteEditor.kt `FormatPill`, `EriPopup`, NoteEri.kt | only bold/heading/bullet/check | L | ERI popup is common-able (NoteEri uses `RepositoryEriBackend`); image picker needs PHPicker (Swift); mic needs AVAudioRecorder (Swift); drawing needs PencilKit/Canvas |
| G10 | Reminders («Remind me»), push notifications, home widget, share-sheet receive (ACTION_SEND), App Shortcuts | NoteReminders.kt, push/, widget/ | missing | L | Swift (WidgetKit, share extension, UNUserNotification); push already designed in 2026-11-15-ios-push doc |
| G11 | Wide layout (list + editor side by side, focus mode) | NotesHome.kt | single pane | M | iPad only; N/A on iPhone MVP |
| G12 | Onboarding (QR, OIDC, import profile) | `core:onboarding` (Chat agent) | «Connect» text screen | n/a | owned by the Chat agent |
| G13 | Italian copy for the new strings | values-it | the 52 core strings are translated | S | add with each feature |
| G14 | Fixture richer than 4 notes (conflict, unsynced, older months) to see states | n/a | 4 notes | S | dev only |

Not possible / out of scope on iOS: Android widget, ACTION_SEND intent, UnifiedPush notifications, Nextcloud-style
`PickVisualMedia` (replaced by PHPicker, Swift), stylus ink editor (would be PencilKit). The first PR covers G1-G6, G13, G14;
then G7, G8; G9-G10 are reported as remaining.

## Wave 2 status (2026-11-16, SPEC 272)

| # | Status |
|---|--------|
| G8 | Settings now has the ERI switch (phone-local; Android also binds it to the web app setting, not on iOS). |
| G9 | **Done**: image attach (PHPicker + attachments endpoint), drawing (Compose sheet, `eri-ink` JSON shared with Android, PNG via Skia), dictation (AVAudioRecorder WAV), ERI orb + Ask ERI popup. Not done: drawing «more room» and local drafts. Images: `assets/parity/ios/notes/wave2-*.webp`. |
| G10 | **Reminders not done**: Android's are server-side (`/v1/note-reminders`) and delivered by push, which iOS lacks; design in SPEC 272 (server call + local notification, pull-first). **Share extension not done**: the `xcodeproj` gem can add an `app_extension` target and the generator needs no new tool, but handing the shared text to the app needs an App Group, which unsigned simulator builds and the free Apple account do not give; evaluated and skipped. Widget and App Shortcuts: not done. |
| G11 | Skipped (iPad wide layout; the owner tests on an iPhone). |

## Update 2026-11-18: gap table re-derived from the code (SPEC 402)

The table above was written on 16/11 and is stale: since then the iOS app got the rich list and editor (SPEC 239, 241, old PR 356, old PR 374,
#376), the ERI orb, images, drawing and dictation (SPEC 272, PR #399, `c078d43b2`) and Keychain/sign-in fixes (PR `d8a18b1b8`). This section was
re-derived by reading the code of both apps, not the old table. Android = `apps/brain-android/app-notes` + `core/notes`; iOS =
`:app-ios-note` + the shared `core/notes/.../ui/NotesApp.kt`, `NotesList.kt`, `NotesScreens.kt` + `apps/brain-ios/ERINote`.
States: **has** (same behaviour), **partial**, **missing**, **impossible** (needs the paid Apple Developer account, or no iOS
equivalent). Effort S (under half a day), M, L. «common» = Compose in `:core:notes` / `:app-ios-note` commonMain or iosMain Kotlin;
«Swift» = a file under `apps/brain-ios/ERINote` registered in `generate-xcodeproj.rb`. Priority is for a daily, non-technical user:
P1 = she notices every day or loses data / trust without it, P2 = nice and expected, P3 = rare or cosmetic.

| Area | Android feature (file) | iOS state | Evidence on iOS | Effort / how | Prio |
|------|------------------------|-----------|-----------------|--------------|------|
| List | Period groups (this week, month, month+year), card v2 (star, folder chip, checklist chip, conflict chip, not-synced icon), count line, search with clear button, empty states (`NotesHome.kt`, `NoteGroups.kt`) | **has** | `NotesList.kt` `NotesListContent`, `NoteCardV2`; `NotePeriods` (common, `NotePeriodsTest`) | done | |
| List | Gear in the list header next to the drawer button | **partial** (settings only through the drawer) | `NotesListContent` has `onMenu` only | S, common | P3 |
| List | Wide layout: list + editor side by side, focus mode (`NotesHome.kt`, `NotesPrefs.listHidden`) | **missing** (iPad / landscape) | single pane in `NotesApp` | M, common | P3 (owner uses an iPhone) |
| Drawer | All, favourites, nested folders, new folder, trash, settings, sync dot | **has** | `NotesDrawerContent`, `NoteFolderDialog` | done | |
| Editor | Top bar (back, star, share, ⋮), meta row (folder chip, date, save state), Preview with tappable checkboxes, folder dialog, delete dialog | **has** | `NoteEditorScreen`, `MetaRow`, `NotePreview`; share = `ShareSheet.kt` (UIActivityViewController) | done | |
| Editor | Format pill: bold, headings 1-3, code inline/block, bullet, checklist (`NoteEditor.kt FormatPill`) | **has** | same `FormatPill` composable | done | |
| Editor | ⋮ menu «Remind me» (`NoteReminders.kt`: presets in an hour / this evening / tomorrow 9, own date and time, list and cancel; server `/v1/note-reminders`, delivered by push) | **missing** | none; SPEC 272 deferred it «no APNs» | M, common + Kotlin `UNUserNotificationCenter` in iosMain (no Swift). Local notification on the phone, server record kept so Android and the web see it | **P1** |
| Editor | Conflict banner, «resolve» button; «N conflict copies made» snackbar after a sync (`NotesHome.kt` `conflictsMade`) | banner **has**; snackbar **missing** | `ConflictBanner` yes; `SyncCoordinator.conflictsMade` is collected nowhere in `NotesApp` | S, common | P2 |
| Editor | Images (picker, upload, inline, remove), drawings (sheet, eri-ink JSON shared, edit), dictation (server speech-to-text), ERI orb + Ask ERI popup | **has** | SPEC 272; `IosNoteTools.kt`, `DrawingScreen.kt`, `NoteEriPopup.kt` | done | |
| Editor | Drawing: «more room below», local drafts (`ink/InkFiles.kt`) | **missing** | SPEC 272 «not done» | M, common | P3 |
| Editor | Ask ERI «open in chat» (`onAskChat`, `chat_missing_*` dialogs: opens ERI Chat) | **missing** | `onAskChat = null` | S, Swift (`UIApplication.open` of the Chat URL scheme, which does not exist yet) | P3 |
| Trash | List, restore, delete forever, empty, days left (`NotesTrash.kt`) | **has** | `TrashScreen`, `NotesTrashViewModel` | done | |
| Search | Offline full-text, prefix, debounce | **has** | `NotesListViewModel`, FTS in `core:store` | done | |
| Offline | SQLite store, queue of local edits, flush on leaving the note and on app stop | **has** | `SqliteNoteStore`, `ON_STOP` flush | done | |
| Sync | Sync when the app comes to the foreground, and again when the network is back (the app retries every 15 s while offline) (`NotesHome.kt` `LifecycleStartEffect`, `LaunchedEffect(online)`) | **missing**: iOS syncs once at launch and after local edits | `NotesApp` `LaunchedEffect(env)` only; nothing reacts to resume or to the server coming back | S, common (`LifecycleResumeEffect`, `reachability.onlineFlow`) | **P1** (a note edited on another device stays invisible until the app is killed; an offline note stays unsent) |
| Sync | Settings: sync card (pending, conflicts, «sync now», error text per cause: not linked, shared account, auth, unavailable) | **partial**: pending, conflicts, «sync now», raw error | `NoteSettingsScreen` shows `status.error` verbatim | S, common (`NotesApi.status()` already exists) | P2 |
| Account | Account card: who, server, token prefix, change token, log out (keep or lose unsent notes), switch profile (`SettingsScreen.kt` → `AccountSection`); token-rejected banner on every screen (`WithTokenBanner`) | **missing**: no way to sign out or change the token; an expired token only shows a raw `auth` error | `NoteApp.kt` Pairing only; `AccountSection`/`WithTokenBanner` live in `core:onboarding` commonMain and ERI Chat iOS already uses them (`ChatAccount.kt`) | M, common | **P1** |
| Settings | Theme (system/light/dark), text size, ERI switch | **has**, phone-local | `NoteSettings` (UserDefaults) | done | |
| Settings | Theme, text size and «ERI reads notes» follow the web setting (`AppSettingsMirror`, SPEC 182) | **missing** (phone-local) | `NoteSettings` | M, common (`appsettings` mirror is Android-only; would need a common port) | P3 |
| Settings | Notification channels card (`NotifyPrefsCard`) and ERI Note push (UnifiedPush, `push/`) | **impossible** without APNs | no `aps-environment` entitlement on a free account | paid account: push design in `docs/design/2026-11-15-ios-push-and-background-sync.md` | P2 (when the account exists) |
| Onboarding | Server address + token, QR, sign-in with provider, invite (`core:onboarding`) | **has** | `NoteApp.kt` `Pairing` (shared `OnboardingScreen`) | done | |
| Share-in | `ACTION_SEND`: text from any app becomes a note (`MainActivity.kt`) | **impossible** on the free account | a Share Extension needs an App Group to hand the text to the app | paid account (App Group), then M, Swift extension | P2 |
| Widget | Home widget with the latest notes and «+» (`widget/NotesWidget.kt`) | **impossible** on the free account | WidgetKit needs an extension and an App Group | paid account, L, Swift | P2 |
| Shortcuts | «New note» launcher shortcut / widget «+» (`ACTION_NEW_NOTE`) | **missing** | ERI Brain has `AppShortcuts.swift`; Note has none | S-M, Swift App Intent in the main app (no extension, no App Group): possible on the free account | P2 (not done in this round: needs a tap to verify, Swift never compiled by CI) |
| Deep links | `NoteLink` from a notification opens a note, other profile switches first | **missing** | no URL scheme or `onOpenURL` | S, Swift + common; useful once push/reminders exist: a tapped local reminder should open its note | P2 (local reminder tap is part of the reminders PR) |
| Android-only plumbing | `SyncWork` (WorkManager sync in the background), keeping notes after logout (`KeptNotes.kt`) | **impossible / n.a.** | iOS has no WorkManager; `BGAppRefreshTask` is best-effort and not worth it for notes | background sync: paid-account-free `BGTaskScheduler` works but iOS decides when, so not promised | P3 |

Not in the old table and **not** a gap: the grey `##` (same as Android), Italian copy (en + it resources of `:core:notes` cover the shared screens).

### What this round does (SPEC 402, 409, 410)

1. **PR 1 (SPEC 402)**: this table; sync on foreground and when the server comes back (S); the «conflict copies made» snackbar; the gear in the list header.
2. **PR 2 (SPEC 409)**: the account card and the token banner (change token, log out, switch profile), the sync error text per cause.
3. **PR 3 (SPEC 410)**: «Remind me» with local notifications (UNUserNotificationCenter from Kotlin) plus the server record; a tapped reminder opens its note.

### Status after the three PRs (2026-11-19)

| Row | State |
|-----|-------|
| Sync on return / when the server is back; conflict notice; gear in the header | **done** (SPEC 402) |
| Account card, token banner, sync error text | **done** (SPEC 409); not done: «keep the notes on this phone» at logout |
| «Remind me» | **done** as local notifications + the server record (SPEC 410); a reminder set elsewhere reaches iOS only when the app is opened |
| Left for later (free account): wide layout (iPad), App Shortcut «New note» (Swift, App Intent in the main app), drawing «more room» and local drafts, web-synced settings, Ask ERI «open in chat» | open, P2-P3 |
| Left for the paid account: push (Notifiche card), share extension, widget | open |

### What needs the paid Apple Developer account

Push (APNs: Notifiche card, server-side reminders delivered while the app is closed on any device), Share Extension (App Group to pass the
text), Widget (WidgetKit extension + App Group), Live Activities. With the free account the reminders of PR 3 are **local**: they fire
on the phone that scheduled them (re-planned from the server list whenever the app opens), and a free-account build expires every 7 days.
