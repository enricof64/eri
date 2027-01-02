// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import io.github.enricof64.eri.files.Invitation
import io.github.enricof64.eri.files.InviteNotice
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.files.UploadWorkPlan
import io.github.enricof64.eri.files.WorkNext
import io.github.enricof64.eri.shared.nav.FilesLink
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import platform.BackgroundTasks.BGAppRefreshTask
import platform.BackgroundTasks.BGAppRefreshTaskRequest
import platform.BackgroundTasks.BGProcessingTask
import platform.BackgroundTasks.BGProcessingTaskRequest
import platform.BackgroundTasks.BGTaskScheduler
import platform.Foundation.NSDate
import platform.Foundation.NSLocale
import platform.Foundation.NSUserDefaults
import platform.Foundation.dateWithTimeIntervalSinceNow
import platform.Foundation.preferredLanguages
import platform.UIKit.UIApplication
import platform.UIKit.UIBackgroundTaskIdentifier
import platform.UIKit.UIBackgroundTaskInvalid
import platform.UserNotifications.UNAuthorizationOptionAlert
import platform.UserNotifications.UNAuthorizationOptionBadge
import platform.UserNotifications.UNAuthorizationOptionSound
import platform.UserNotifications.UNMutableNotificationContent
import platform.UserNotifications.UNNotificationRequest
import platform.UserNotifications.UNNotificationSound
import platform.UserNotifications.UNUserNotificationCenter

// What the Swift host (apps/brain-ios/ERIFiles) calls. Top-level functions on purpose: they reach Swift as `FilesHooksKt.<name>`, the
// same shape the other iOS apps use for their links.

/** BGTaskScheduler wants its handlers registered before the app has finished launching: call from `didFinishLaunching`, once. */
fun registerFilesBackground() = IosFilesBackground.register()

/** The app went to the background: ask the system to run the upload queue and the invitation check later (spec 1016.4). */
fun filesDidEnterBackground() = IosFilesBackground.onEnterBackground()

/**
 * Asks once for the notification permission, when there is a profile to notify for. The Swift host calls it when no alert of its own is on
 * screen (the delete-guard notice first, one at a time): iOS puts its permission prompt over whatever is showing, and a notice the person did
 * not get to read is worse than a prompt that waits for the next return to the app.
 */
fun filesAskNotifications() = IosFilesBackground.askNotifications()

/** A tapped link (URL scheme `eri-files`, or the link inside a notification). True when it was one ERI Files answers. */
fun handleFilesLink(url: String): Boolean {
    if (!FilesLink.isInvitations(url)) return false
    FilesRuntime.shared.invitationLink.value = true
    return true
}

private const val UPLOAD_TASK = "io.github.enricof64.eri.files.ios.upload"
private const val INVITES_TASK = "io.github.enricof64.eri.files.ios.invitations"
private const val ASKED_KEY = "eri.files.notifAsked"
private fun seenKey(profileId: String) = "eri.files.invites.seen.$profileId"

/**
 * Work the system runs when the app is not on screen. Two tasks, both opportunistic (iOS decides when, and may not at all: Low Power Mode,
 * Background App Refresh off, an app the person force-quit):
 *  - `upload`, a processing task with network: drains the SAME [UploadManager] queue the screen uses (one per profile, through
 *    [FilesRuntime]), with the rules of Android's worker ([UploadWorkPlan]). A request goes in when the app leaves the screen with jobs waiting.
 *  - `invitations`, an app refresh: asks each profile's server for offers waiting for an answer and posts a LOCAL notification for the ones
 *    not announced before. It is not a push: it arrives when iOS runs the refresh, not the moment the offer is made.
 */
@OptIn(ExperimentalForeignApi::class)
internal object IosFilesBackground {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var registered = false

    fun register() {
        if (registered) return
        registered = true
        val scheduler = BGTaskScheduler.sharedScheduler
        scheduler.registerForTaskWithIdentifier(UPLOAD_TASK, null) { task ->
            if (task is BGProcessingTask) runUploads(task) else task?.setTaskCompletedWithSuccess(false)
        }
        scheduler.registerForTaskWithIdentifier(INVITES_TASK, null) { task ->
            if (task is BGAppRefreshTask) runInvitations(task) else task?.setTaskCompletedWithSuccess(false)
        }
    }

    fun onEnterBackground() {
        val pending = runCatching { FilesRuntime.shared.sessionsToServe().any { it.second.uploads.hasPending() } }.getOrDefault(false)
        if (pending) { scheduleUploads(0); graceWindow() }
        if (runCatching { FilesRuntime.shared.sessionsToServe().isNotEmpty() }.getOrDefault(false)) scheduleInvitations()
    }

    fun askNotifications() {
        val d = NSUserDefaults.standardUserDefaults
        if (d.boolForKey(ASKED_KEY)) return
        if (runCatching { FilesRuntime.shared.sessionsToServe().isEmpty() }.getOrDefault(true)) return
        d.setBool(true, forKey = ASKED_KEY)
        UNUserNotificationCenter.currentNotificationCenter()
            .requestAuthorizationWithOptions(UNAuthorizationOptionAlert or UNAuthorizationOptionSound or UNAuthorizationOptionBadge) { _, _ -> }
    }

    private fun scheduleUploads(delayMs: Long) {
        val r = BGProcessingTaskRequest(identifier = UPLOAD_TASK)
        r.requiresNetworkConnectivity = true
        r.requiresExternalPower = false
        if (delayMs > 0) r.earliestBeginDate = NSDate.dateWithTimeIntervalSinceNow(delayMs / 1000.0)
        BGTaskScheduler.sharedScheduler.submitTaskRequest(r, null)
    }

    private fun scheduleInvitations() {
        val r = BGAppRefreshTaskRequest(identifier = INVITES_TASK)
        // not sooner than 15 minutes: the system spaces refreshes by its own rules anyway
        r.earliestBeginDate = NSDate.dateWithTimeIntervalSinceNow(15 * 60.0)
        BGTaskScheduler.sharedScheduler.submitTaskRequest(r, null)
    }

    /** About half a minute of grace after leaving the screen, so a chunk in flight can finish before the system suspends the app. */
    private fun graceWindow() {
        val app = UIApplication.sharedApplication
        var id: UIBackgroundTaskIdentifier = UIBackgroundTaskInvalid
        var ended = false
        fun end() { if (!ended) { ended = true; app.endBackgroundTask(id) } }
        id = app.beginBackgroundTaskWithExpirationHandler { end() }
        scope.launch { delay(25_000); end() }
    }

    // ---- uploads

    private fun runUploads(task: BGProcessingTask) {
        var wake: Long? = null
        val job = scope.launch {
            for ((_, ses) in FilesRuntime.shared.sessionsToServe()) {
                val w = drainQueue(ses.uploads)
                if (w != null) wake = minOf(wake ?: w, w)
            }
        }
        // the system is taking the time back: stop; the manager puts the job that was cut in the state that asks the server first
        task.expirationHandler = { job.cancel() }
        job.invokeOnCompletion { cause ->
            val left = runCatching { FilesRuntime.shared.sessionsToServe().any { it.second.uploads.hasPending() } }.getOrDefault(false)
            if (left) scheduleUploads(wake ?: 60_000)
            task.setTaskCompletedWithSuccess(cause == null)
        }
    }

    /** One profile's queue until it is empty or only waits; the milliseconds to come back after, or null. Same loop as Android's UploadWorker. */
    private suspend fun drainQueue(mgr: UploadManager): Long? {
        mgr.start()
        if (!mgr.hasPending()) { mgr.dismissFinished(); return null }
        var rounds = 0
        while (true) {
            val before = mgr.jobs.value
            val wake = mgr.drain()
            when (val next = UploadWorkPlan.after(before, mgr.jobs.value, wake, nowMs())) {
                WorkNext.Finished -> break
                is WorkNext.WaitHere -> delay(next.ms)
                is WorkNext.WakeLater -> return next.ms
            }
            if (++rounds > 500) return 60_000
        }
        mgr.dismissFinished()
        return null
    }

    // ---- invitations

    private fun runInvitations(task: BGAppRefreshTask) {
        val job = scope.launch { checkInvitations() }
        task.expirationHandler = { job.cancel() }
        job.invokeOnCompletion { cause ->
            scheduleInvitations()   // an app refresh is one shot: ask for the next
            task.setTaskCompletedWithSuccess(cause == null)
        }
    }

    private suspend fun checkInvitations() {
        val defaults = NSUserDefaults.standardUserDefaults
        for ((p, ses) in FilesRuntime.shared.sessionsToServe()) {
            val received = try {
                ses.backend.refreshCapabilities()
                ses.backend.invitations().received
            } catch (e: CancellationException) { throw e } catch (e: Exception) { continue }   // an older server has no offers; a bad moment says nothing
            val fresh = InviteNotice.fresh(received, InviteNotice.decode(defaults.stringForKey(seenKey(p.id))))
            defaults.setObject(InviteNotice.encode(InviteNotice.remember(received)), forKey = seenKey(p.id))
            if (fresh.isNotEmpty()) announce(p.id, fresh)
        }
    }

    /** One notification per profile (a newer one replaces it). Generic words: no file or person name on a lock screen. */
    private fun announce(profileId: String, fresh: List<Invitation>) {
        val italian = ((NSLocale.preferredLanguages.firstOrNull() as? String) ?: "en").startsWith("it")
        val content = UNMutableNotificationContent()
        content.setTitle("ERI Files")
        content.setBody(
            if (fresh.size == 1) { if (italian) "Ti hanno offerto una condivisione. Aprila per accettare o rifiutare." else "A share was offered to you. Open it to accept or decline." }
            else { if (italian) "${fresh.size} condivisioni aspettano la tua risposta." else "${fresh.size} offers are waiting for your answer." },
        )
        content.setSound(UNNotificationSound.defaultSound)
        content.setThreadIdentifier("files-invitations")
        content.setUserInfo(mapOf<Any?, Any?>("link" to FilesLink.invitationsLink(fresh.singleOrNull()?.id)))
        val request = UNNotificationRequest.requestWithIdentifier("files-invitations-$profileId", content, null)
        UNUserNotificationCenter.currentNotificationCenter().addNotificationRequest(request, null)
    }
}
