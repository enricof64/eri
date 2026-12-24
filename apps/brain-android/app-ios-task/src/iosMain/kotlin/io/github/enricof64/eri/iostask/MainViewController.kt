// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iostask

import io.github.enricof64.eri.shared.push.ApnsSync
import io.github.enricof64.eri.shared.push.IosApns
import io.github.enricof64.eri.shared.push.RepositoryApnsRemote
import io.github.enricof64.eri.shared.model.ApprovalDecision
import platform.Foundation.NSBundle
import platform.UIKit.UIDevice
import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.IosKeychain
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import io.github.enricof64.eri.store.TasksSchema
import io.github.enricof64.eri.store.openIosSqlDb
import io.github.enricof64.eri.tasks.data.SqliteTaskStore
import io.github.enricof64.eri.tasks.data.dirty
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.sync.ApiTasksRemote
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.reminders.IosReminders
import io.github.enricof64.eri.tasks.reminders.ReminderController
import io.github.enricof64.eri.tasks.dictation.TaskDictationSource
import io.github.enricof64.eri.tasks.ui.TasksEnv
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.receiveAsFlow
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSFileManager
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUUID
import platform.Foundation.NSUserDomainMask
import platform.UIKit.UIViewController
import kotlin.time.Clock

/**
 * Called from the SwiftUI `App.init`, before the first screen: the notification delegate must exist when the system hands
 * over a tap that launched the app (SPEC §401).
 */
fun installReminders() = IosReminders.install()

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController {
    IosReminders.install()
    val dev = DevLaunchConfig.read()
    val keychain = IosKeychain.create()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    // SPEC 770: this app's login stays on offer to the other three (debug fixture runs publish nothing)
    if (dev == null) IosKeychain.publishLogin(profiles, "tasks")
    // sees every authenticated answer, so the account card can say when the server rejects the token
    val watch = SessionWatch(profiles, ::nowMillis)
    val http = brainHttpClient(observer = watch::observe)
    val repository = BrainRepository(profiles, http)
    // SPEC §460: remote push (APNs). The token comes from the Swift app delegate (apps/brain-ios/Shared/EriPush.swift)
    val apnsSync = ApnsSync(
        profiles, UserDefaultsKeyValueStorage(), RepositoryApnsRemote(repository), app = "tasks",
        bundleId = NSBundle.mainBundle.bundleIdentifier ?: "io.github.enricof64.eri.tasks.ios",
        deviceId = { UIDevice.currentDevice.identifierForVendor?.UUIDString ?: "ios" },
        locale = { NSLocale.preferredLanguages.firstOrNull()?.toString() ?: "en" },
    )
    val accounts = AccountManager(profiles, repository::verify, watch, beforeLogout = { p -> apnsSync.unregister(p, IosApns.currentToken()) }, revokeToken = { server, token -> repository.authApi().logout(server, token) }) { server, code -> repository.redeemPairing(server, code).token }
    if (dev == null) {
        IosApns.start(
            CoroutineScope(SupervisorJob() + Dispatchers.Default), apnsSync, profiles, onLink = { link -> taskLinks.trySend(link) },   // SPEC §792: a check-in opens its card, a shared list its list
            deny = { id, nonce -> repository.sections().decideApproval(id, ApprovalDecision.DENY, nonce) },
            checkin = { id, answer -> io.github.enricof64.eri.shared.push.PushActions.answerCheckin(profiles, repository, id, answer) },
            ack = { ids -> io.github.enricof64.eri.shared.push.PushActions.ack(profiles, repository, ids) },
            reconcile = { io.github.enricof64.eri.shared.push.PushActions.unread(repository, "tasks") },
        )
    }
    val hooks = TaskLogoutHooks(
        unsyncedOf = { p -> unsynced(p.id) },
        syncOf = { p -> live[p.id]?.env?.sync?.syncNow(force = true); unsynced(p.id) },
        cleanupOf = { p -> deleteFiles(p.id) },
    )
    val env = TaskAppEnv(
        repository = repository,
        onUnpaired = { io.github.enricof64.eri.shared.share.AppGroupWidgets.clear(io.github.enricof64.eri.shared.widgets.WidgetSnapshots.TASK_FILE) },
        openSession = { profileId ->
            val s = openSession(repository, http, profileId, dev?.fixture == true, dev?.keep == true, accounts, hooks, pushEnabled = dev == null)
            live[profileId] = s
            TasksSession(s.env, close = { live.remove(profileId); s.close() }, prepare = s.prepare)
        },
        devPrepare = { dev?.seed(profiles) },
    )
    return ComposeUIViewController { TaskApp(env) }
}

/** The open session of each profile (the account card counts and syncs its unsent tasks). */
private val live = mutableMapOf<String, TasksSession>()

/** One profile's SQLite file (`Application Support/ERITask`). */
private fun dbFile(profileId: String) = "${tasksDirectory()}/tasks-${profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")}.db"

/** Tasks of [profileId] that are not on the server yet: from its open session, else from its file. */
private suspend fun unsynced(profileId: String): Int {
    live[profileId]?.let { return it.env.store.dirty().size }
    val file = dbFile(profileId)
    if (!NSFileManager.defaultManager.fileExistsAtPath(file)) return 0
    val store = SqliteTaskStore(openIosSqlDb(file, TasksSchema))
    return try { store.dirty().size } finally { store.close() }
}

/** Signing out: the profile's tasks do not stay on the phone. */
@OptIn(ExperimentalForeignApi::class)
private fun deleteFiles(profileId: String) {
    val file = dbFile(profileId)
    listOf("", "-wal", "-shm", "-journal").forEach { NSFileManager.defaultManager.removeItemAtPath(file + it, null) }
}

private fun deviceLanguage(): String = NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2) ?: "en"

private fun nowMillis(): Long = Clock.System.now().toEpochMilliseconds()

/** «5 minutes ago» for the last sync. */
private fun relativeAgo(thenMillis: Long): String = io.github.enricof64.eri.ui.platform.relativeTimeText(thenMillis, nowMillis())

/** The tasks of [profileId]: their SQLite file (one per profile) and their sync. */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private fun openSession(
    repository: BrainRepository, http: io.ktor.client.HttpClient, profileId: String, fixture: Boolean = false, keep: Boolean = false,
    accounts: AccountManager, hooks: LogoutHooks, pushEnabled: Boolean = false,
): TasksSession {
    val file = dbFile(profileId)
    val account: @androidx.compose.runtime.Composable () -> Unit = { TaskAccountCard(accounts, hooks) }
    // DEBUG SEAM (-eriDevFixture): a throwaway file with invented tasks and no sync; never in release builds.
    if (fixture && !keep) NSFileManager.defaultManager.removeItemAtPath(file, null)
    val store = SqliteTaskStore(openIosSqlDb(file, TasksSchema))
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    val newId = { NSUUID().UUIDString }
    if (fixture) {
        val ops = TaskOps(store, ::nowMillis, newId)
        // no reminders in the fixture: the system permission alert would cover every screenshot
        return TasksSession(
            env = TasksEnv(
                store, ops, null, scope, ::nowMillis, dev = DevLaunchConfig.readState(), assistantName = "ERI",
                planner = { TaskFixture.plan(::nowMillis) }, splitter = { TaskFixture.steps(it) }, accountSection = account,
                relativeAgo = ::relativeAgo, profileKey = profileId, newId = newId,
            ),
            close = { scope.cancel(); store.close() },
            prepare = { if (!keep || store.all().isEmpty()) TaskFixture.seed(store, ::nowMillis) },
        )
    }
    val api = ApiTasksRemote.apiOf(repository, http, profileId)
    val engine = SyncEngine(store, ApiTasksRemote(api), ::nowMillis, newId)
    val reachability = ServerReachability(clock = ::nowMillis)
    val sync = SyncCoordinator(store, engine, reachability, scope)
    val ops = TaskOps(store, ::nowMillis, newId, onLocalChange = { sync.requestSoon() })
    // the phone's notifications follow the reminders of the tasks (SPEC §401): local, no server, no entitlement
    val reminders = ReminderController(store, IosReminders.Platform(), scope, ::nowMillis, ops = ops).also { it.start(IosReminders.events) }
    // SPEC §471: the «today» widget follows the store; it stops with the session's scope
    io.github.enricof64.eri.tasks.domain.TaskWidget.feed(scope, store, ::nowMillis) {
        io.github.enricof64.eri.shared.share.AppGroupWidgets.write(io.github.enricof64.eri.shared.widgets.WidgetSnapshots.TASK_FILE, it)
    }
    return TasksSession(
        env = TasksEnv(
            store, ops, sync, scope, ::nowMillis, reminders = reminders, accountSection = account,
            online = reachability.onlineFlow, relativeAgo = ::relativeAgo, pushEnabled = pushEnabled, profileKey = profileId, newId = newId,
            // the words the phone's parser could not place go to the server's (SPEC §44, as on Android); offline = none
            parser = { text, lists, labels ->
                if (!reachability.online()) null else api().parse(text, deviceLanguage(), Clock.System.now().toString(), lists, labels)
            },
            // the orb dictates with ERI's own speech-to-text (SPEC 441/445): the recording goes to the ERI server, nothing else
            dictation = TaskDictationSource(
                tools = IosTaskTools(),
                transcribe = { wav, lang -> repository.transcribe().transcribe(wav, lang) },
                offline = { sync.status.value.offline },
            ),
            linkRequests = taskLinks.receiveAsFlow(),
            // SPEC §470: tasks shared from other apps (the share extension's inbox in the App Group; empty without one)
            shareDrain = { io.github.enricof64.eri.shared.share.AppGroupInbox.drainTexts(io.github.enricof64.eri.shared.share.ShareInbox.APP_TASK, io.github.enricof64.eri.shared.share.ShareInbox::taskTitle) },
            // «Plan the day» and «Break into steps»: the server's model (SPEC §44); both throw `network` when offline
            api = api,
            planner = { api().plan(Clock.System.now().toString(), deviceLanguage()) },
            splitter = { t ->
                // a task already on the server is read there (its notes, its existing steps); else its text
                val onServer = t.remoteId != null && t.remoteListId != null && !t.dirty
                api().breakdown(if (onServer) t.remoteListId else null, if (onServer) t.remoteId else null, t.fields.title, t.fields.notes, deviceLanguage()).steps
            },
        ),
        close = { sync.stop(); scope.cancel(); store.close() },
    )
}

/**
 * `Application Support/ERITask`: not Caches (the system may purge it, and it holds unsent edits); excluded from the
 * iCloud backup (a cache of the server: a restored backup must not resurrect old edits next to a newer server).
 */
@OptIn(ExperimentalForeignApi::class)
private fun tasksDirectory(): String {
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
    val dir = "$base/ERITask"
    NSFileManager.defaultManager.createDirectoryAtPath(dir, true, null, null)
    NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    return dir
}

/** SPEC §471: taps on the widget (`eri-task://new`, `eri-task://task/<id>`) waiting for a session; the Swift `onOpenURL` calls [handleTaskLink]. */
private val taskLinks = kotlinx.coroutines.channels.Channel<String>(kotlinx.coroutines.channels.Channel.BUFFERED)

/** True = the link was for ERI Task. */
fun handleTaskLink(url: String): Boolean {
    val t = io.github.enricof64.eri.shared.widgets.WidgetSnapshots.linkTarget(url, "eri-task") ?: return false
    val key = when {
        t == "new" -> "new"
        t.startsWith("task/") -> t.removePrefix("task/")
        else -> return false
    }
    taskLinks.trySend(key)
    return true
}
