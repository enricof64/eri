// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.shared.push.ApnsSync
import io.github.enricof64.eri.shared.push.IosApns
import io.github.enricof64.eri.shared.push.RepositoryApnsRemote
import io.github.enricof64.eri.shared.model.ApprovalDecision
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.IosKeychain
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import kotlinx.coroutines.launch
import io.github.enricof64.eri.chatui.ios.IosComposerTools
import platform.Foundation.NSDate
import platform.Foundation.timeIntervalSince1970
import platform.Foundation.NSBundle
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages
import platform.UIKit.UIDevice
import platform.UIKit.UIViewController

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController {
    // the approval texts follow the device language (Android sets the same in its Application)
    io.github.enricof64.eri.shared.model.ApprovalLogic.languageProvider = { NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2) ?: "en" }
    // The active profile lives in the Keychain (token) and NSUserDefaults (server, name); the real
    // onboarding screen will add profiles, until then DevLaunchConfig can (debug builds only).
    val dev = DevLaunchConfig.read()
    val keychain = IosKeychain.create()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    // SPEC 770: this app's login stays on offer to the other three (debug fixture runs publish nothing)
    if (dev == null) IosKeychain.publishLogin(profiles, "chat")
    // sees every authenticated answer, so the account card can say when the server rejects the token
    val session = SessionWatch(profiles) { (NSDate().timeIntervalSince1970 * 1000).toLong() }
    // SPEC §404: the space of the open chat (in memory) rides on its requests as `X-Brain-Space`, as on Android
    val spaces = io.github.enricof64.eri.shared.spaces.SpaceStore(UserDefaultsKeyValueStorage(), profiles)
    val repository = BrainRepository(profiles, brainHttpClient(observer = session::observe, spaces = spaces::headerFor), spaces)
    // SPEC §460: remote push (APNs). The token comes from the Swift app delegate (apps/brain-ios/Shared/EriPush.swift)
    val apnsSync = ApnsSync(
        profiles, UserDefaultsKeyValueStorage(), RepositoryApnsRemote(repository), app = "chat",
        bundleId = NSBundle.mainBundle.bundleIdentifier ?: "io.github.enricof64.eri.chat.ios",
        deviceId = { UIDevice.currentDevice.identifierForVendor?.UUIDString ?: "ios" },
        locale = { NSLocale.preferredLanguages.firstOrNull()?.toString() ?: "en" },
    )
    val accounts = AccountManager(profiles, repository::verify, session, beforeLogout = { p -> apnsSync.unregister(p, IosApns.currentToken()) }, revokeToken = { server, token -> repository.authApi().logout(server, token) }) { server, code -> repository.redeemPairing(server, code).token }
    if (dev == null) {
        IosApns.start(
            CoroutineScope(SupervisorJob() + Dispatchers.Default), apnsSync, profiles, onLink = null,
            deny = { id, nonce -> repository.sections().decideApproval(id, ApprovalDecision.DENY, nonce) },
            checkin = { id, answer -> io.github.enricof64.eri.shared.push.PushActions.answerCheckin(profiles, repository, id, answer) },
            ack = { ids -> io.github.enricof64.eri.shared.push.PushActions.ack(profiles, repository, ids) },
            reconcile = { io.github.enricof64.eri.shared.push.PushActions.unread(repository, "chat") },
        )
    }
    val offlineStorage = IosOfflineStorage(UserDefaultsKeyValueStorage())
    val env = ChatAppEnv(
        repository = repository,
        hello = ::iosHello,
        composerPrefs = io.github.enricof64.eri.chatui.composer.KeyValueComposerPrefs(UserDefaultsKeyValueStorage()),
        focusStore = io.github.enricof64.eri.chatui.focus.KeyValueFocusStore(UserDefaultsKeyValueStorage()),
        seenStore = { id -> io.github.enricof64.eri.chatui.KeyValueChatSeenStore(UserDefaultsKeyValueStorage(), id) { NSDate().timeIntervalSince1970 } },
        agentFilterStore = { id -> io.github.enricof64.eri.shared.history.profileAgentFilterStore(UserDefaultsKeyValueStorage(), id) },
        // the microphone: the fixture has no audio (its button only shows the permission notice)
        voice = if (dev?.fixture == true) FixtureVoiceHost(scripted = dev.voice) else IosChatVoice(
            connect = { h -> repository.assistSocket().connect(h) },
            hello = ::iosHello,
        ),
        devPrepare = { dev?.seed(profiles) },
        devFixture = dev?.fixture == true,
        devOpenChat = dev?.openChat,
        devAutoSend = dev?.autoSend,
        devNewChat = dev?.newChat == true,
        devMailState = dev?.mailState,
        devSearch = dev?.search,
        devConnect = dev?.connect,
        tools = IosComposerTools(canned = dev?.canned == true),
        devDictate = dev?.dictate,
        devPick = dev?.pick,
        devFilter = dev?.filter,
        devPanel = dev?.panel,
        artifactPlatform = io.github.enricof64.eri.chatui.ios.artifacts.IosArtifactPlatform(),
        devArtifact = dev?.artifact,
        devArtifactMode = dev?.artifactMode,
        devCodeSession = dev?.codeSession,
        devCodeTab = dev?.codeTab,
        devCodeNew = dev?.codeNew == true,
        approvalGate = IosApprovalGate(),
        accounts = accounts,
        devPage = dev?.page,
        offline = offlineStorage::forProfile,
        autonomyCache = offlineStorage::autonomyCache,
        galleryResume = { id -> io.github.enricof64.eri.chatui.panel.KeyValueGalleryResumePrefs(UserDefaultsKeyValueStorage(), id) },
        secureScreen = io.github.enricof64.eri.chatui.ios.iosSecureScreen(),
        offlineRetain = { ids ->
            offlineStorage.retain(ids)
            // a profile that is gone takes its list of work spaces with it
            kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.Default).launch {
                spaces.state.value.keys.filter { it !in ids }.forEach { spaces.forget(it) }
            }
        },
        devAirplane = dev?.airplane == true,
        devAirplaneBackAfter = dev?.airplaneBackAfter,
        deviceTools = io.github.enricof64.eri.chatui.ios.phone.IosPhoneTools(),
        pdf = io.github.enricof64.eri.chatui.ios.phone.IosPdfPlatform(),
        devPhone = dev?.phone,
        devSource = dev?.source,
        devIntent = dev?.intent,
        devWorkDialog = dev?.workDialog,
        devFocus = dev?.focus,
        devImageMode = dev?.imageMode,
        devVoice = dev?.voice == true,
        shareNext = ::nextChatShare,
    )
    return ComposeUIViewController { ChatApp(env) }
}

/** The `hello` of this device: a stable id per install (vendor id), the app version, the language. */
private fun iosHello(): ClientMessage.Hello {
    val lang = NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2)?.lowercase()?.takeIf { it.length == 2 } ?: "en"
    return ClientMessage.Hello(
        deviceId = UIDevice.currentDevice.identifierForVendor?.UUIDString ?: "ios",
        appVersion = NSBundle.mainBundle.objectForInfoDictionaryKey("CFBundleShortVersionString") as? String ?: "0",
        lang = lang,
        tts = false,
    )
}
