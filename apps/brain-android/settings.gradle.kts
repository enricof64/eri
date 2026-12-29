// SPDX-License-Identifier: MPL-2.0
// apps/brain-android — the Android apps of the Second Brain family, on one core.
//
//   :androidApp        Second Brain (dashboard + side-key Assist + notifications)
//   :app-chat          ERI Chat (chats by project; a shell for now)
//   :app-notes         ERI Note (offline-first notes on Nextcloud Notes)
//   :app-tasks         ERI Task (offline-first tasks on CalDAV/Vikunja via /v1/tasks)
//   :app-phone         ERI Phone (dialer: keypad, recents, contacts, WhatsApp per contact; SPEC §189)
//   :app-messaggi      ERI Message (unified WhatsApp/SMS/RCS chat list and conversation over Matrix)
//   :app-files         ERI Files (shell for now; the screens come with S1's next step; docs/dev/eri-files-app.md)
//   :app-mail          ERI Mail (phones: unified inbox, conversation, search, archive/star/snooze through an offline outbox, encrypted cache, app lock; docs/dev/eri-mail-app.md)
//   :app-archive       ERI Archive (Android file manager with ERI Files built in; skeleton, spec 1000; not released)
//   :app-auto          ERI Auto (ERI in Android Auto only: a small companion app for Google Play; minimal permissions)
//   :core:model        REST/WS models, JSON, storage interfaces            (KMP)
//   :core:network      HTTP/WS clients, profiles and tokens, brain:// links (KMP)
//   :core:assist       Assist logic: voice, tools, local tiers, calls       (KMP)
//   :core:designsystem theme, components, Markdown                          (KMP + Compose Multiplatform)
//   :core:chatui       ERI Chat conversation: reducer, controller, screens       (KMP + Compose Multiplatform, SPEC §212)
//   :core:phone        ERI Phone shared part: strings, model, T9, recents, view model   (KMP + Compose Multiplatform, SPEC §540)
//   :core:onboarding   add a profile (token/QR)                             (Android + iOS)
//   :core:push         UnifiedPush registration, push service and «Nega» bases (Android)
//   :core:sync         sync loop (common) + WorkManager worker/schedule (Android) (Note, Task)
//   :core:store        SQLite of Note/Task/Messaggi: SQL layer, schemas, stores  (KMP)
//   :core:wiki         the native wiki (SPEC §806, W10): API, offline cache, pure logic, screens; hosted by ERI Note  (KMP + Compose Multiplatform)
//   :core:messaggi     ERI Message shared: strings now; domain, Matrix client, screens next  (KMP + Compose Multiplatform, SPEC 530)
//   :core:brainshell   frame of ERI Brain on iOS: pairing gate, tabs, settings, link router (KMP + Compose Multiplatform, SPEC §230)
//   :core:today        «Oggi» of ERI Brain on iOS: day from /v1/agenda/widget, controller, screen (KMP + Compose Multiplatform, SPEC §230)
//   :core:kanban       ERI Board (SPEC §778): shared Kanban contract (rank, move, delta; golden-tested) + renderer     (KMP + Compose Multiplatform)
//   :core:financeui    ERI Finance app (docs/dev/eri-finance-app.md): standalone Compose Multiplatform screens (Home, Family, account detail), demo mode, app gate (KMP + CMP)
//   :core:finance      ERI Finance (SPEC §905): contract models, read-only client, repository + cache, Today/Portfolio/Budget state, demo (KMP, no UI yet)
//   :core:files        ERI Files app contract (S0, docs/dev/eri-files-app.md): server models, FilesBackend + Capabilities, name rules, repository, upload queue, FakeBackend (KMP, no UI yet)
//   :core:filesui      ERI Files screens: browse, search, preview (boards 1, 3, 4), PDF engine interface, local-file host  (KMP + Compose Multiplatform)
//   :core:scanengine   OpenCV document-scanner engine of ERI Files: Canny detection, refinement, plausibility, deskew, filters  (Android, Apache-2.0 per file)
//   :core:devices      network scanners (eSCL) and printers (IPP) for ERI Files: model, saved devices, LAN guard, clients, discovery interface  (KMP)
//   :core:mail         ERI Mail app contract: unified-inbox models, HTTP backend, encrypted offline cache + size policy, outbox, device snooze, controllers, FakeBackend  (KMP, no UI)
//   :core:mailui       ERI Mail screens: inbox, conversation, search, settings, app lock, demo  (KMP + Compose Multiplatform)
//
// Module graph and rules: README.md, section "Architettura". Server contract:
// docs/brain-assist/SPEC.md at the repository root.
pluginManagement {
    // Convention plugins (compileSdk, minSdk, signing, R8, versioning).
    includeBuild("build-logic")
    repositories {
        google()
        // CI only: Maven Central answers 429 to shared runners; Google's mirror of Central is asked first (a 404 falls through to Central).
        if (System.getenv("CI") != null) maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        // CI only: Maven Central answers 429 to shared runners; Google's mirror of Central is asked first (a 404 falls through to Central).
        if (System.getenv("CI") != null) maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
        // Solo per android-vad (Silero VAD, MIT), pubblicato su JitPack e non su Maven Central.
        maven("https://jitpack.io") {
            content { includeGroup("com.github.gkonovalov.android-vad") }
        }
    }
}

rootProject.name = "brain-android"

include(":core:model")
include(":core:network")
include(":core:assist")
include(":core:designsystem")
include(":core:chatui")
include(":core:onboarding")
include(":core:push")
include(":core:sync")
include(":core:notes")
include(":core:tasks")
include(":core:phone")
include(":core:store")
include(":core:today")
include(":core:kanban")
include(":core:finance")
include(":core:files")
include(":core:filesui")
include(":core:scanengine")
include(":core:devices")
include(":core:mail")
include(":core:mailui")
include(":core:financeui")
include(":core:messaggi")
include(":core:wiki")
include(":core:brainshell")
include(":androidApp")
include(":app-chat")
include(":app-notes")
include(":app-tasks")
include(":app-phone")
include(":app-messaggi")
include(":app-auto")
include(":app-files")
include(":app-archive")
include(":app-finance")
include(":app-mail")
include(":app-ios-chat")
include(":app-ios-note")
include(":app-ios-task")
include(":app-ios-brain")
include(":app-ios-files")
include(":app-ios-finance")
