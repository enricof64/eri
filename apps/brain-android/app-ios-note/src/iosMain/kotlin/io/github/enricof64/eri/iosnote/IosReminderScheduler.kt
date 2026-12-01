// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosnote

import io.github.enricof64.eri.notes.reminders.PendingReminder
import io.github.enricof64.eri.notes.reminders.ReminderScheduler
import kotlinx.cinterop.ExperimentalForeignApi
import platform.Foundation.NSDate
import platform.Foundation.NSNumber
import platform.Foundation.timeIntervalSince1970
import platform.UserNotifications.UNAuthorizationOptionAlert
import platform.UserNotifications.UNAuthorizationOptionSound
import platform.UserNotifications.UNAuthorizationStatusDenied
import platform.UserNotifications.UNAuthorizationStatusNotDetermined
import platform.UserNotifications.UNMutableNotificationContent
import platform.UserNotifications.UNNotification
import platform.UserNotifications.UNNotificationPresentationOptionBanner
import platform.UserNotifications.UNNotificationPresentationOptionList
import platform.UserNotifications.UNNotificationPresentationOptionSound
import platform.UserNotifications.UNNotificationPresentationOptions
import platform.UserNotifications.UNNotificationRequest
import platform.UserNotifications.UNNotificationResponse
import platform.UserNotifications.UNNotificationSound
import platform.UserNotifications.UNTimeIntervalNotificationTrigger
import platform.UserNotifications.UNUserNotificationCenter
import platform.UserNotifications.UNUserNotificationCenterDelegateProtocol
import platform.darwin.NSObject
import kotlin.coroutines.resume
import kotlin.coroutines.suspendCoroutine

/**
 * «Remind me» on iOS without push (SPEC §410): a reminder is a LOCAL notification of this app, scheduled with `UNUserNotificationCenter`
 * (no entitlement, no Apple Developer account needed). The system keeps it across app restarts and reboots and shows it when the app is closed.
 *
 * The request identifier is [PREFIX] + the reminder id; `userInfo` carries the note key and the time, so [pending] can say which note
 * each one is for without a database. A tap on the notification is handed to [onOpen] with the note key.
 */
@OptIn(ExperimentalForeignApi::class)
class IosReminderScheduler(onOpen: (String) -> Unit) : ReminderScheduler {
    private val center = UNUserNotificationCenter.currentNotificationCenter()
    // the center keeps its delegate weakly: this object holds it for the life of the app
    private val delegate = Delegate(onOpen)

    init { center.delegate = delegate }

    override val available: Boolean = true

    override suspend fun requestPermission(): Boolean = suspendCoroutine { k ->
        center.getNotificationSettingsWithCompletionHandler { settings ->
            when (settings?.authorizationStatus) {
                UNAuthorizationStatusNotDetermined ->
                    center.requestAuthorizationWithOptions(UNAuthorizationOptionAlert or UNAuthorizationOptionSound) { granted, _ -> k.resume(granted) }
                UNAuthorizationStatusDenied, null -> k.resume(false)
                else -> k.resume(true)   // authorized, provisional, ephemeral
            }
        }
    }

    override suspend fun pending(): List<PendingReminder> = suspendCoroutine { k ->
        center.getPendingNotificationRequestsWithCompletionHandler { requests ->
            k.resume(requests.orEmpty().mapNotNull { r ->
                val req = r as? UNNotificationRequest ?: return@mapNotNull null
                val id = req.identifier.takeIf { it.startsWith(PREFIX) }?.removePrefix(PREFIX) ?: return@mapNotNull null
                val info = req.content.userInfo
                val key = info["key"] as? String ?: return@mapNotNull null
                val at = (info["at"] as? NSNumber)?.longLongValue ?: return@mapNotNull null
                PendingReminder(id, key, at)
            })
        }
    }

    override fun schedule(r: PendingReminder, title: String, body: String) {
        val content = UNMutableNotificationContent().apply {
            setTitle(title)
            setBody(body)
            setSound(UNNotificationSound.defaultSound)
            setUserInfo(mapOf<Any?, Any?>("key" to r.noteKey, "at" to NSNumber(long = r.at)))
        }
        val seconds = (r.at - NSDate().timeIntervalSince1970.toLong()).coerceAtLeast(1).toDouble()
        val trigger = UNTimeIntervalNotificationTrigger.triggerWithTimeInterval(seconds, repeats = false)
        center.addNotificationRequest(UNNotificationRequest.requestWithIdentifier(PREFIX + r.id, content, trigger), withCompletionHandler = null)
    }

    override fun cancel(id: String) {
        center.removePendingNotificationRequestsWithIdentifiers(listOf(PREFIX + id))
    }

    private class Delegate(private val onOpen: (String) -> Unit) : NSObject(), UNUserNotificationCenterDelegateProtocol {
        /** The app is open: still show the banner (iOS hides it by default). */
        override fun userNotificationCenter(
            center: UNUserNotificationCenter,
            willPresentNotification: UNNotification,
            withCompletionHandler: (UNNotificationPresentationOptions) -> Unit,
        ) {
            withCompletionHandler(UNNotificationPresentationOptionBanner or UNNotificationPresentationOptionList or UNNotificationPresentationOptionSound)
        }

        /** A tap on the notification: open its note. */
        override fun userNotificationCenter(
            center: UNUserNotificationCenter,
            didReceiveNotificationResponse: UNNotificationResponse,
            withCompletionHandler: () -> Unit,
        ) {
            (didReceiveNotificationResponse.notification.request.content.userInfo["key"] as? String)?.let(onOpen)
            withCompletionHandler()
        }
    }

    private companion object {
        const val PREFIX = "eri-note-reminder:"
    }
}
