// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.shared.push.ApnsSync
import io.github.enricof64.eri.shared.push.IosApns
import io.github.enricof64.eri.shared.push.RepositoryApnsRemote
import io.github.enricof64.eri.shared.model.ApprovalDecision
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.brainshell.BrainShell
import io.github.enricof64.eri.brainshell.BrainShellEnv
import io.github.enricof64.eri.brainshell.MoreSection
import io.github.enricof64.eri.brainshell.ShellRouter
import io.github.enricof64.eri.brainshell.ShellTab
import io.github.enricof64.eri.assist.voice.IosVoiceAudio
import io.github.enricof64.eri.brainshell.voice.VoicePlatform
import io.github.enricof64.eri.brainshell.sections.AgendaView
import io.github.enricof64.eri.brainshell.sections.devAgendaView
import io.github.enricof64.eri.brainshell.sections.FixtureSectionsBackend
import io.github.enricof64.eri.brainshell.sections.FixtureTodayBackend
import io.github.enricof64.eri.today.RepositoryTodayBackend
import io.github.enricof64.eri.brainshell.sections.RepositorySectionsBackend
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.IosKeychain
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import platform.Foundation.NSBundle
import platform.Foundation.NSDate
import platform.Foundation.NSDateFormatter
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages
import platform.Foundation.timeIntervalSince1970
import platform.UIKit.UIDevice
import platform.UIKit.UIViewController

/** The one router of the app: the SwiftUI side forwards every `brain://` URL to [handleBrainLink]. */
private val router = ShellRouter()

/** `true` when [url] was a `brain://` link the app took (called from `.onOpenURL`, an App Shortcut, the QR sheet's fallback). */
fun handleBrainLink(url: String): Boolean = router.onLink(url)

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController {
    // the approval texts follow the device language (Android sets the same in its Application)
    io.github.enricof64.eri.shared.model.ApprovalLogic.languageProvider = { NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2) ?: "en" }
    val dev = DevLaunchConfig.read()
    val keychain = IosKeychain.create()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    // SPEC 770: this app's login stays on offer to the other three (debug fixture runs publish nothing)
    if (dev == null) IosKeychain.publishLogin(profiles, "brain")
    // sees every authenticated answer: a 401 to the active token shows «change token»
    val session = SessionWatch(profiles) { (NSDate().timeIntervalSince1970 * 1000).toLong() }
    val http = if (dev?.workFixture == true) brainHttpClient(io.github.enricof64.eri.brainshell.work.WorkFixture.engine()) else brainHttpClient(observer = session::observe)
    // SPEC 681: the spaces of each profile (Progetti reads them); the repository only reads them, it adds no header by itself (§131)
    val spaces = io.github.enricof64.eri.shared.spaces.SpaceStore(UserDefaultsKeyValueStorage(), profiles)
    val repository = BrainRepository(profiles, http, spaces)
    // SPEC §460: remote push (APNs). The token comes from the Swift app delegate (apps/brain-ios/Shared/EriPush.swift)
    val apnsSync = ApnsSync(
        profiles, UserDefaultsKeyValueStorage(), RepositoryApnsRemote(repository), app = "brain",
        bundleId = NSBundle.mainBundle.bundleIdentifier ?: "io.github.enricof64.eri.brain.ios",
        deviceId = { UIDevice.currentDevice.identifierForVendor?.UUIDString ?: "ios" },
        locale = { NSLocale.preferredLanguages.firstOrNull()?.toString() ?: "en" },
    )
    val accounts = AccountManager(profiles, repository::verify, session, beforeLogout = { p -> apnsSync.unregister(p, IosApns.currentToken()) }, revokeToken = { server, token -> repository.authApi().logout(server, token) }) { server, code -> repository.redeemPairing(server, code).token }
    if (dev == null) {
        IosApns.start(
            CoroutineScope(SupervisorJob() + Dispatchers.Default), apnsSync, profiles, onLink = { link -> router.onLink(link) },
            deny = { id, nonce -> repository.sections().decideApproval(id, ApprovalDecision.DENY, nonce) },
            checkin = { id, answer -> io.github.enricof64.eri.shared.push.PushActions.answerCheckin(profiles, repository, id, answer) },
            ack = { ids -> io.github.enricof64.eri.shared.push.PushActions.ack(profiles, repository, ids) },
            reconcile = { io.github.enricof64.eri.shared.push.PushActions.unread(repository, "brain") },
        )
    }
    val iosVoice = IosVoiceAudio()
    val offlineStorage = IosOfflineStorage(UserDefaultsKeyValueStorage())
    val approvalGate = IosApprovalGate()
    // the phone's timer (a local notification) and location for the server's `device_action` (SPEC §400), as in ERI Chat
    val deviceTools = io.github.enricof64.eri.chatui.ios.phone.IosPhoneTools()
    val workServices = io.github.enricof64.eri.brainshell.work.SharedBrainServices(
        profiles, spaces, http, repository,
        io.github.enricof64.eri.shared.sections.SectionsRepository(profiles, http), CoroutineScope(SupervisorJob() + Dispatchers.Default),
    )
    val env = BrainShellEnv(
        repository = repository,
        // the person page's «edit name and numbers»: the phone's own contact screen (UNVERIFIED, written without a Mac)
        editContact = IosContactEditor::open,
        // a fixture run has no server to list work spaces: no Progetti section
        work = if (dev?.fixture == true) null else io.github.enricof64.eri.brainshell.work.WorkEnv(workServices, IosWorkHost(repository), devTab = dev?.workTab, devTicket = dev?.workTicket, devProject = dev?.workProject, devChat = dev?.workChat, devProfile = dev?.workProfile == true),
        accounts = accounts,
        hello = ::iosHello,
        appVersion = appVersion(),
        devPrepare = { dev?.seed(profiles); if (dev?.workFixture == true) router.open(MoreSection.PROJECTS); dev?.tab?.let { devOpen(it) }; dev?.openChat?.let { router.openConversation(it) }; dev?.link?.let { router.onLink(it) } },
        today = ::iosToday,
        // DEBUG SEAM `-eriDevMemory <id>` (fixture ids m1..m4): opens that memory in Memorie, with `-eriDevTab memories`
        devOpenMemory = if (dev != null) platform.Foundation.NSUserDefaults.standardUserDefaults.stringForKey("eriDevMemory")?.takeIf { it.isNotBlank() } else null,
        voicePlatform = if (dev?.fixture == true) null else iosVoice.let { v -> VoicePlatform({ v.kit() }, v.permission) },
        prefs = UserDefaultsKeyValueStorage(),
        todayBackend = if (dev?.fixture == true) { _ -> FixtureTodayBackend(::iosToday) } else { r -> RepositoryTodayBackend(r) { iosHello().lang } },
        sections = if (dev?.fixture == true) { _ -> FixtureSectionsBackend(::iosToday) } else { r -> RepositorySectionsBackend(r) },
        // SPEC 456 (supersedes the light tab of §403): the chat tab IS the ERI Chat screen: filter row, side panel (projects, agents,
        // schedules, Code), artifacts, model/thinking/Deep Search, second opinion, attachments, dictation. The «Needs you» card stays in Oggi.
        chatBackend = if (dev?.fixture == true) { _ -> FixtureChatBackend(filters = true) } else { r -> io.github.enricof64.eri.chatui.RepositoryChatBackend(r, filters = true, needsYouCard = false) },
        chatFull = io.github.enricof64.eri.chatui.ChatFullEnv(
            approvalGate = approvalGate,
            artifactPlatform = io.github.enricof64.eri.chatui.ios.artifacts.IosArtifactPlatform(),
            pdf = io.github.enricof64.eri.chatui.ios.phone.IosPdfPlatform(),
            deviceTools = deviceTools,
            fixture = dev?.fixture == true,
            secureScreen = io.github.enricof64.eri.chatui.ios.iosSecureScreen(),
            autonomyCache = if (dev?.fixture == true) null else offlineStorage::autonomyCache,
            galleryResume = if (dev?.fixture == true) null else ({ id: String -> io.github.enricof64.eri.chatui.panel.KeyValueGalleryResumePrefs(UserDefaultsKeyValueStorage(), id) }),
        ),
        chatTools = io.github.enricof64.eri.chatui.ios.IosComposerTools(canned = false),
        chatComposerPrefs = if (dev?.fixture == true) null else io.github.enricof64.eri.chatui.composer.KeyValueComposerPrefs(UserDefaultsKeyValueStorage()),
        chatDeviceTools = deviceTools,
        chatFocusStore = io.github.enricof64.eri.chatui.focus.KeyValueFocusStore(UserDefaultsKeyValueStorage()),
        chatAgentFilterStore = if (dev?.fixture == true) null else ({ id: String -> io.github.enricof64.eri.shared.history.profileAgentFilterStore(UserDefaultsKeyValueStorage(), id) }),
        approvalGate = approvalGate,
        chatOffline = if (dev?.fixture == true) null else offlineStorage::forProfile,
        chatOfflineRetain = if (dev?.fixture == true) null else offlineStorage::retain,
        chatSeen = { id -> io.github.enricof64.eri.chatui.KeyValueChatSeenStore(UserDefaultsKeyValueStorage(), id) { NSDate().timeIntervalSince1970 } },
        // SPEC §472: the voice Diario entry and the Agenda's local reminders (a fixture run has neither: no microphone, no notification centre)
        journalRecorder = if (dev?.fixture == true || dev?.workFixture == true) null else IosJournalRecorder(),
        agendaReminderPlatform = if (dev?.fixture == true || dev?.workFixture == true) null else IosAgendaReminders(),
        // SPEC 898, OFF until tried on a device (see OfflinePackIos.kt)
        offlinePack = if (dev != null) null else offlinePackHost(repository),
    )
    return ComposeUIViewController { BrainShell(env, router) }
}

/** DEBUG SEAM (`-eriDevTab`): opens a tab or a section of «Altro» at launch. */
private fun devOpen(name: String) {
    when (name.lowercase()) {
        "today" -> router.select(ShellTab.TODAY)
        "agenda" -> router.select(ShellTab.AGENDA)
        "agenda-week" -> { devAgendaView = AgendaView.WEEK; router.select(ShellTab.AGENDA) }
        "agenda-month" -> { devAgendaView = AgendaView.MONTH; router.select(ShellTab.AGENDA) }
        "eri", "chat" -> router.select(ShellTab.CHAT)
        "memories" -> router.select(ShellTab.MEMORIES)
        "more" -> router.select(ShellTab.MORE)
        "notifications" -> router.open(MoreSection.NOTIFICATIONS)
        "journal" -> router.open(MoreSection.JOURNAL)
        "settings" -> router.open(MoreSection.SETTINGS)
        "health" -> router.open(MoreSection.HEALTH)
        "finance" -> router.open(MoreSection.FINANCE)
        "contacts" -> router.open(MoreSection.CONTACTS)
        "wiki" -> router.open(MoreSection.WIKI)
        "graph" -> router.open(MoreSection.GRAPH)
        "calls" -> router.open(MoreSection.CALLS)
        "files" -> router.open(MoreSection.FILES)
        "system" -> router.open(MoreSection.SYSTEM)
    }
}

/** Today's date `YYYY-MM-DD` in the phone's time zone. */
private fun iosToday(): String {
    val f = NSDateFormatter()
    f.dateFormat = "yyyy-MM-dd"
    f.locale = NSLocale(localeIdentifier = "en_US_POSIX")
    return f.stringFromDate(NSDate())
}

private fun appVersion(): String = NSBundle.mainBundle.objectForInfoDictionaryKey("CFBundleShortVersionString") as? String ?: "0"

/** The `hello` of this device: a stable id per install (vendor id), the app version, the language. */
private fun iosHello(): ClientMessage.Hello {
    val lang = NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2)?.lowercase()?.takeIf { it.length == 2 } ?: "en"
    return ClientMessage.Hello(
        deviceId = UIDevice.currentDevice.identifierForVendor?.UUIDString ?: "ios",
        appVersion = appVersion(),
        lang = lang,
        tts = false,
    )
}
