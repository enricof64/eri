// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosnote

import io.github.enricof64.eri.shared.push.ApnsSync
import io.github.enricof64.eri.shared.push.IosApns
import io.github.enricof64.eri.shared.push.RepositoryApnsRemote
import io.github.enricof64.eri.shared.model.ApprovalDecision
import platform.Foundation.NSBundle
import platform.UIKit.UIDevice
import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.notes.data.SqliteNoteStore
import io.github.enricof64.eri.notes.eri.RepositoryEriBackend
import io.github.enricof64.eri.notes.sync.ApiNotesRemote
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import io.github.enricof64.eri.notes.sync.SyncEngine
import io.github.enricof64.eri.notes.ui.NotesEnv
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.ui.NoteSettings
import io.github.enricof64.eri.notes.reminders.NoteReminders
import io.github.enricof64.eri.notes.ui.NotesLogoutHooks
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.receiveAsFlow
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.IosKeychain
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import io.github.enricof64.eri.store.NotesSchema
import io.github.enricof64.eri.store.openIosSqlDb
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSDate
import platform.Foundation.NSDateFormatter
import platform.Foundation.NSFileManager
import platform.Foundation.NSLocale
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.timeIntervalSince1970
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUUID
import platform.Foundation.NSUserDomainMask
import platform.Foundation.currentLocale
import platform.Foundation.preferredLanguages
import platform.Foundation.dateWithTimeIntervalSince1970
import platform.UIKit.UIViewController

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController {
    val dev = DevLaunchConfig.read()
    val keychain = IosKeychain.create()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    // SPEC 770: this app's login stays on offer to the other three (debug fixture runs publish nothing)
    if (dev == null) IosKeychain.publishLogin(profiles, "notes")
    // sees every authenticated answer, so the account card and the banner can say when the server refuses the token
    val session = SessionWatch(profiles) { nowSeconds() * 1000 }
    val repository = BrainRepository(profiles, brainHttpClient(observer = session::observe))
    // SPEC §460: remote push (APNs). The token comes from the Swift app delegate (apps/brain-ios/Shared/EriPush.swift)
    val apnsSync = ApnsSync(
        profiles, UserDefaultsKeyValueStorage(), RepositoryApnsRemote(repository), app = "notes",
        bundleId = NSBundle.mainBundle.bundleIdentifier ?: "io.github.enricof64.eri.notes.ios",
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
            reconcile = { io.github.enricof64.eri.shared.push.PushActions.unread(repository, "notes") },
        )
    }
    val sessions = OpenNoteSessions()
    // a tapped reminder: each tap is delivered once, to whichever session is open (a tap before the UI exists waits in the channel)
    val taps = Channel<String>(Channel.BUFFERED)
    val scheduler = IosReminderScheduler { taps.trySend(it) }
    val logoutHooks = NotesLogoutHooks(
        activeId = { profiles.state.value.active?.id },
        liveStore = { sessions.get(it)?.env?.store },
        liveSync = { sessions.get(it)?.env?.sync },
        unsyncedOnDisk = ::unsyncedOnDisk,
        deleteLocal = ::deleteNotesFiles,
    )
    val env = NoteAppEnv(
        repository = repository,
        openSession = { profileId -> openSession(repository, profileId, fixture = dev?.fixture == true, canned = dev?.canned == true, scheduler = scheduler, taps = taps) },
        devPrepare = { dev?.seed(profiles) },
        onUnpaired = { io.github.enricof64.eri.shared.share.AppGroupWidgets.clear(io.github.enricof64.eri.shared.widgets.WidgetSnapshots.NOTE_FILE) },
        devOpen = dev?.open,
        devSearch = dev?.search,
        devNewText = dev?.newText,
        devDrawer = dev?.drawer == true,
        dates = IosNoteDates,
        share = ::shareNoteText,
        devPreview = dev?.preview == true,
        settings = NoteSettings(UserDefaultsKeyValueStorage()),
        devScreen = dev?.screen,
        devEri = dev?.eri == true,
        devRemind = dev?.remind == true,
        accounts = accounts,
        logoutHooks = logoutHooks,
        sessions = sessions,
    )
    return ComposeUIViewController { NoteApp(env) }
}

private fun nowSeconds(): Long = NSDate().timeIntervalSince1970.toLong()

/** The SQLite file of [profileId] and its side files. */
private fun notesFiles(profileId: String): List<String> = notesFile(profileId).let { f -> listOf(f, "$f-wal", "$f-shm", "$f-journal") }

private fun notesFile(profileId: String) = "${notesDirectory()}/notes-$profileId.db"

/** Unsent notes of a profile that is not open now (the person is about to log it out); 0 when it has no file. */
@OptIn(ExperimentalForeignApi::class)
private suspend fun unsyncedOnDisk(profileId: String): Int {
    val file = notesFile(profileId)
    if (!NSFileManager.defaultManager.fileExistsAtPath(file)) return 0
    val store = SqliteNoteStore(openIosSqlDb(file, NotesSchema))
    return try { store.dirty().size } finally { store.close() }
}

/** Logging out deletes the notes of that profile from the phone (they stay on the server). */
@OptIn(ExperimentalForeignApi::class)
private suspend fun deleteNotesFiles(profileId: String) {
    notesFiles(profileId).forEach { NSFileManager.defaultManager.removeItemAtPath(it, null) }
    // the pages of the native wiki cached for this profile (SPEC §806) leave with its notes
    NSFileManager.defaultManager.removeItemAtPath(wikiDirectory(notesDirectory(), profileId), null)
}

/** The notes of [profileId]: their SQLite file (one per profile) and their sync. */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private fun openSession(
    repository: BrainRepository, profileId: String, fixture: Boolean, canned: Boolean,
    scheduler: IosReminderScheduler, taps: Channel<String>,
): NotesSession {
    val dir = notesDirectory()
    // A fixture run never touches the real profile's file.
    val file = if (fixture) "$dir/fixture-${nowSeconds()}.db" else notesFile(profileId)
    val store = SqliteNoteStore(openIosSqlDb(file, NotesSchema))
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    if (fixture) seedFixtureLocal(store)
    val remote = if (fixture) FixtureNotesRemote(::nowSeconds) else ApiNotesRemote(repository, profileId)
    val engine = SyncEngine(
        store = store,
        remote = remote,
        clock = ::nowSeconds,
        conflictTitle = { title, at -> "$title (conflict ${conflictDate(at)})" },
        untitled = "Note",
        newId = { NSUUID().UUIDString },
    )
    val reachability = ServerReachability(clock = { nowSeconds() * 1000 })
    val sync = SyncCoordinator(store, engine, reachability, scope)
    // SPEC §471: the «latest notes» widget follows the store (a fixture run has none); it stops with the session's scope
    if (!fixture) io.github.enricof64.eri.notes.data.NoteWidget.feed(scope, store, ::nowSeconds) { io.github.enricof64.eri.shared.share.AppGroupWidgets.write(io.github.enricof64.eri.shared.widgets.WidgetSnapshots.NOTE_FILE, it) }
    return NotesSession(
        env = NotesEnv(
            store, sync, scope, ::nowSeconds, newId = { NSUUID().UUIDString }, remote = remote, reachability = reachability,
            tools = IosNoteTools(cannedImage = if (fixture && canned) fixturePng() else null),
            reminders = NoteReminders(scheduler, remote, ::nowSeconds, newId = { NSUUID().UUIDString }),
            openRequests = kotlinx.coroutines.flow.merge(taps.receiveAsFlow(), noteLinks.receiveAsFlow()),
            // SPEC §470: notes shared from other apps (the share extension's inbox in the App Group; empty without one)
            shareDrain = { io.github.enricof64.eri.shared.share.AppGroupInbox.drainTexts(io.github.enricof64.eri.shared.share.ShareInbox.APP_NOTE, io.github.enricof64.eri.shared.share.ShareInbox::noteText) },
            eri = if (fixture) FixtureEriBackend() else RepositoryEriBackend(repository) { (NSLocale.preferredLanguages.firstOrNull() as? String)?.substringBefore("-") ?: "en" },
            // SPEC §806 (W10): the native wiki, only against a real server (a fixture run has none)
            wiki = if (fixture) null else iosNotesWiki(repository, profileId, dir),
        ),
        close = { sync.stop(); scope.cancel(); store.close() },
    )
}

/** SPEC §471: taps on the widget (`eri-note://new`, `eri-note://note/<id>`) waiting for a session; the Swift `onOpenURL` calls [handleNoteLink]. */
private val noteLinks = Channel<String>(Channel.BUFFERED)

/** True = the link was for ERI Note. */
fun handleNoteLink(url: String): Boolean {
    // SPEC §809.5: `eri-note://wiki/<page id>` (or brain://wiki/<id>) opens the Wiki section on that page; only an id travels
    io.github.enricof64.eri.notes.ui.wikiPageIdOfLink(url)?.let { io.github.enricof64.eri.notes.ui.NotesWikiLink.pageId = it; return true }
    val t = io.github.enricof64.eri.shared.widgets.WidgetSnapshots.linkTarget(url, "eri-note") ?: return false
    val key = when {
        t == "new" -> "new"
        t.startsWith("note/") -> "l:" + t.removePrefix("note/")
        else -> return false
    }
    noteLinks.trySend(key)
    return true
}

/** DEBUG SEAM: a conflict copy, which only the phone's store can hold (the in-memory server cannot make one). */
private fun seedFixtureLocal(store: SqliteNoteStore) {
    val t = nowSeconds()
    kotlinx.coroutines.runBlocking {
        store.insert(LocalNote(localId = "fx-conflict", title = "Meeting notes (conflict)", content = "Meeting notes (conflict)\n\nMy version of the agenda.\n",
            category = "Work", modified = t - 600, conflict = true, rev = 1))
    }
}

/** `Application Support/ERINote`: not Caches (the system may purge it, and it holds unsent edits); excluded from iCloud backup (a cache of the server). */
@OptIn(ExperimentalForeignApi::class)
private fun notesDirectory(): String {
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
    val dir = "$base/ERINote"
    NSFileManager.defaultManager.createDirectoryAtPath(dir, true, null, null)
    NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    return dir
}

private fun conflictDate(epochSeconds: Long): String {
    val f = NSDateFormatter()
    f.locale = NSLocale.currentLocale
    f.dateFormat = NSDateFormatter.dateFormatFromTemplate("dMMMHHmm", 0u, NSLocale.currentLocale) ?: "d MMM HH:mm"
    return f.stringFromDate(NSDate.dateWithTimeIntervalSince1970(epochSeconds.toDouble()))
}
