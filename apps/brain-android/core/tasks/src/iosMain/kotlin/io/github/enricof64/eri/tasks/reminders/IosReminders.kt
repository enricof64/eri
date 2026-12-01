// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.reminders

import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.action_done
import io.github.enricof64.eri.tasks.resources.action_snooze_hour
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import org.jetbrains.compose.resources.getString
import platform.Foundation.NSCalendar
import platform.Foundation.NSCalendarUnitDay
import platform.Foundation.NSCalendarUnitHour
import platform.Foundation.NSCalendarUnitMinute
import platform.Foundation.NSCalendarUnitMonth
import platform.Foundation.NSCalendarUnitSecond
import platform.Foundation.NSCalendarUnitYear
import platform.Foundation.NSDate
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages
import platform.Foundation.NSURL
import platform.Foundation.dateWithTimeIntervalSince1970
import platform.UIKit.UIApplication
import platform.UIKit.UIApplicationOpenSettingsURLString
import platform.UserNotifications.UNAuthorizationOptionAlert
import platform.UserNotifications.UNAuthorizationOptionBadge
import platform.UserNotifications.UNAuthorizationOptionSound
import platform.UserNotifications.UNAuthorizationStatusAuthorized
import platform.UserNotifications.UNAuthorizationStatusDenied
import platform.UserNotifications.UNAuthorizationStatusEphemeral
import platform.UserNotifications.UNAuthorizationStatusProvisional
import platform.UserNotifications.UNCalendarNotificationTrigger
import platform.UserNotifications.UNMutableNotificationContent
import platform.UserNotifications.UNNotification
import platform.UserNotifications.UNNotificationAction
import platform.UserNotifications.UNNotificationActionOptionForeground
import platform.UserNotifications.UNNotificationCategory
import platform.UserNotifications.UNNotificationCategoryOptionNone
import platform.UserNotifications.UNNotificationDefaultActionIdentifier
import platform.UserNotifications.UNNotificationPresentationOptionBanner
import platform.UserNotifications.UNNotificationPresentationOptionList
import platform.UserNotifications.UNNotificationPresentationOptionSound
import platform.UserNotifications.UNNotificationPresentationOptions
import platform.UserNotifications.UNNotificationRequest
import platform.UserNotifications.UNNotificationResponse
import platform.UserNotifications.UNNotificationSound
import platform.UserNotifications.UNUserNotificationCenter
import platform.UserNotifications.UNUserNotificationCenterDelegateProtocol
import platform.darwin.NSObject
import kotlin.coroutines.resume
import kotlin.experimental.ExperimentalObjCName
import kotlinx.cinterop.ObjCSignatureOverride

/**
 * ERI Task's local notifications on iOS (SPEC §401): `UNUserNotificationCenter`, which needs no entitlement and works on a
 * free Apple account. [install] must run early (the delegate is weak: this object keeps it alive); taps and the two buttons
 * («Done», «In 1 hour») come out of [events].
 */
object IosReminders {
    private const val CATEGORY = "eri.task.reminder"
    private const val ACT_DONE = "eri.task.done"
    private const val ACT_SNOOZE = "eri.task.snooze"
    private const val KEY_ID = "localId"

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val queue = Channel<ReminderEvent>(Channel.UNLIMITED)
    private var installed = false
    private val delegate = Delegate()

    /** Taps and buttons; one consumer (a tap that launched the app waits here until the session starts). */
    val events: Flow<ReminderEvent> = queue.receiveAsFlow()

    /** Sets the delegate and registers the «Done» / «In 1 hour» buttons; safe to call twice. */
    fun install() {
        if (installed) return
        installed = true
        val center = UNUserNotificationCenter.currentNotificationCenter()
        center.delegate = delegate
        // on the main thread: built on the global queue, the action objects crashed the app at launch (EXC_BAD_ACCESS in objc_retain)
        CoroutineScope(SupervisorJob() + Dispatchers.Main).launch {
            // Literals on purpose: with the title from `getString(Res.string.action_done)` the call crashed in objc_retain
            // (EXC_BAD_ACCESS, Kotlin/Native 2.4.21, Xcode 26.6 simulator); a constant string does not. The matching
            // resources (action_done, action_snooze_hour) stay for when that is understood.
            val it = NSLocale.preferredLanguages.firstOrNull()?.toString()?.startsWith("it") == true
            val done = UNNotificationAction.actionWithIdentifier(ACT_DONE, if (it) "Fatto" else "Done", UNNotificationActionOptionForeground)
            val snooze = UNNotificationAction.actionWithIdentifier(ACT_SNOOZE, if (it) "Tra 1 ora" else "In 1 hour", UNNotificationActionOptionForeground)
            val category = UNNotificationCategory.categoryWithIdentifier(CATEGORY, listOf(done, snooze), emptyList<String>(), UNNotificationCategoryOptionNone)
            center.setNotificationCategories(setOf(category))
        }
    }

    private class Delegate : NSObject(), UNUserNotificationCenterDelegateProtocol {
        /** The app is open: show the banner anyway (the default is silence). */
        @ObjCSignatureOverride
        override fun userNotificationCenter(
            center: UNUserNotificationCenter,
            willPresentNotification: UNNotification,
            withCompletionHandler: (UNNotificationPresentationOptions) -> Unit,
        ) {
            withCompletionHandler(UNNotificationPresentationOptionBanner or UNNotificationPresentationOptionList or UNNotificationPresentationOptionSound)
        }

        @ObjCSignatureOverride
        override fun userNotificationCenter(
            center: UNUserNotificationCenter,
            didReceiveNotificationResponse: UNNotificationResponse,
            withCompletionHandler: () -> Unit,
        ) {
            val id = didReceiveNotificationResponse.notification.request.content.userInfo[KEY_ID] as? String
            val action = when (didReceiveNotificationResponse.actionIdentifier) {
                ACT_DONE -> ReminderAction.DONE
                ACT_SNOOZE -> ReminderAction.SNOOZE
                UNNotificationDefaultActionIdentifier -> ReminderAction.OPEN
                else -> null
            }
            if (id != null && action != null) queue.trySend(ReminderEvent(action, id))
            withCompletionHandler()
        }
    }

    /** The [ReminderPlatform] over the system's notification centre. */
    class Platform : ReminderPlatform {
        private val center get() = UNUserNotificationCenter.currentNotificationCenter()

        override suspend fun permission(): ReminderPermission = suspendCancellableCoroutine { k ->
            center.getNotificationSettingsWithCompletionHandler { s ->
                k.resume(
                    when (s?.authorizationStatus) {
                        UNAuthorizationStatusAuthorized, UNAuthorizationStatusProvisional, UNAuthorizationStatusEphemeral -> ReminderPermission.ALLOWED
                        UNAuthorizationStatusDenied -> ReminderPermission.DENIED
                        else -> ReminderPermission.UNKNOWN
                    },
                )
            }
        }

        override suspend fun requestPermission(): ReminderPermission {
            suspendCancellableCoroutine { k ->
                center.requestAuthorizationWithOptions(UNAuthorizationOptionAlert or UNAuthorizationOptionSound or UNAuthorizationOptionBadge) { _, _ -> k.resume(Unit) }
            }
            return permission()
        }

        private suspend fun pending(): List<UNNotificationRequest> = suspendCancellableCoroutine { k ->
            center.getPendingNotificationRequestsWithCompletionHandler { list -> k.resume(list?.filterIsInstance<UNNotificationRequest>().orEmpty()) }
        }

        override suspend fun replaceAll(alarms: List<ReminderAlarm>) {
            val old = pending().map { it.identifier }.filter { it.startsWith(ReminderAlarm.ID_PREFIX) }
            if (old.isNotEmpty()) center.removePendingNotificationRequestsWithIdentifiers(old)
            alarms.forEach { add(it, it.id) }
        }

        override suspend fun scheduleOne(alarm: ReminderAlarm, id: String) = add(alarm, id)

        override suspend fun cancel(localId: String) {
            val ids = pending().map { it.identifier }.filter { it.startsWith(ReminderAlarm.ID_PREFIX + localId + ":") || it == ReminderAlarm.snoozeId(localId) }
            if (ids.isNotEmpty()) center.removePendingNotificationRequestsWithIdentifiers(ids)
            suspendCancellableCoroutine<Unit> { k ->
                center.getDeliveredNotificationsWithCompletionHandler { list ->
                    val delivered = list?.filterIsInstance<UNNotification>().orEmpty()
                        .filter { it.request.content.userInfo[KEY_ID] == localId }.map { it.request.identifier }
                    if (delivered.isNotEmpty()) center.removeDeliveredNotificationsWithIdentifiers(delivered)
                    k.resume(Unit)
                }
            }
        }

        override suspend fun pendingCount(): Int = pending().count { it.identifier.startsWith(ReminderAlarm.ID_PREFIX) }

        override fun openSystemSettings() {
            val url = NSURL.URLWithString(UIApplicationOpenSettingsURLString) ?: return
            UIApplication.sharedApplication.openURL(url, emptyMap<Any?, Any?>(), null)
        }

        private suspend fun add(a: ReminderAlarm, id: String) {
            val content = UNMutableNotificationContent().apply {
                setTitle(a.title)
                setBody(a.body)
                setSound(UNNotificationSound.defaultSound)
                setCategoryIdentifier(CATEGORY)
                setUserInfo(mapOf(KEY_ID to a.localId))
            }
            val date = NSDate.dateWithTimeIntervalSince1970(a.atMillis / 1000.0)
            val parts = NSCalendar.currentCalendar.components(
                NSCalendarUnitYear or NSCalendarUnitMonth or NSCalendarUnitDay or NSCalendarUnitHour or NSCalendarUnitMinute or NSCalendarUnitSecond, date,
            )
            val request = UNNotificationRequest.requestWithIdentifier(id, content, UNCalendarNotificationTrigger.triggerWithDateMatchingComponents(parts, false))
            suspendCancellableCoroutine<Unit> { k -> center.addNotificationRequest(request) { _ -> k.resume(Unit) } }
        }
    }
}
