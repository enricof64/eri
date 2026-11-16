# ERI Note: iOS vs Android parity audit (2026-11-16)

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
| G9 | **Done**: image attach (PHPicker + attachments endpoint), drawing (Compose sheet, `eri-ink` JSON shared with Android, PNG via Skia), dictation (AVAudioRecorder WAV), ERI orb + Ask ERI popup. Not done: drawing «more room» and local drafts. Images: `assets/parity/ios/notes/wave2-*.png`. |
| G10 | **Reminders not done**: Android's are server-side (`/v1/note-reminders`) and delivered by push, which iOS lacks; design in SPEC 272 (server call + local notification, pull-first). **Share extension not done**: the `xcodeproj` gem can add an `app_extension` target and the generator needs no new tool, but handing the shared text to the app needs an App Group, which unsigned simulator builds and the free Apple account do not give; evaluated and skipped. Widget and App Shortcuts: not done. |
| G11 | Skipped (iPad wide layout; the owner tests on an iPhone). |
