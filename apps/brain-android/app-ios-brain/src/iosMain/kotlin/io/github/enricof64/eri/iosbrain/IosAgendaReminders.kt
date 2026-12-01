// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class)

package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.brainshell.sections.AgendaReminderPlan
import io.github.enricof64.eri.brainshell.sections.AgendaReminderPlatform
import io.github.enricof64.eri.brainshell.sections.PlannedReminder
import kotlinx.coroutines.suspendCancellableCoroutine
import platform.Foundation.NSCalendar
import platform.Foundation.NSCalendarUnitDay
import platform.Foundation.NSCalendarUnitHour
import platform.Foundation.NSCalendarUnitMinute
import platform.Foundation.NSCalendarUnitMonth
import platform.Foundation.NSCalendarUnitSecond
import platform.Foundation.NSCalendarUnitYear
import platform.Foundation.NSDate
import platform.Foundation.dateWithTimeIntervalSince1970
import platform.Foundation.timeIntervalSince1970
import platform.UserNotifications.UNAuthorizationOptionAlert
import platform.UserNotifications.UNAuthorizationOptionBadge
import platform.UserNotifications.UNAuthorizationOptionSound
import platform.UserNotifications.UNAuthorizationStatusAuthorized
import platform.UserNotifications.UNAuthorizationStatusEphemeral
import platform.UserNotifications.UNAuthorizationStatusProvisional
import platform.UserNotifications.UNCalendarNotificationTrigger
import platform.UserNotifications.UNMutableNotificationContent
import platform.UserNotifications.UNNotificationRequest
import platform.UserNotifications.UNNotificationSound
import platform.UserNotifications.UNUserNotificationCenter
import kotlin.coroutines.resume

/**
 * The Agenda reminders (SPEC §472) on `UNUserNotificationCenter`: local notifications, no entitlement, works on the free Apple account.
 * It never sets the centre's delegate (another feature, push, may own it): so a reminder that fires while the app is open is not shown as a
 * banner (the system's default for the foreground), which is fine for an event the person is already looking at.
 */
internal class IosAgendaReminders : AgendaReminderPlatform {
    private val center get() = UNUserNotificationCenter.currentNotificationCenter()

    override suspend fun allowed(): Boolean = suspendCancellableCoroutine { k ->
        center.getNotificationSettingsWithCompletionHandler { s ->
            k.resume(s?.authorizationStatus.let { it == UNAuthorizationStatusAuthorized || it == UNAuthorizationStatusProvisional || it == UNAuthorizationStatusEphemeral })
        }
    }

    override suspend fun requestPermission(): Boolean {
        suspendCancellableCoroutine<Unit> { k ->
            center.requestAuthorizationWithOptions(UNAuthorizationOptionAlert or UNAuthorizationOptionSound or UNAuthorizationOptionBadge) { _, _ -> k.resume(Unit) }
        }
        return allowed()
    }

    override suspend fun replace(items: List<PlannedReminder>) {
        val pending = suspendCancellableCoroutine<List<String>> { k ->
            center.getPendingNotificationRequestsWithCompletionHandler { list ->
                k.resume(list?.filterIsInstance<UNNotificationRequest>().orEmpty().map { it.identifier })
            }
        }
        val old = pending.filter { it.startsWith(AgendaReminderPlan.ID_PREFIX) }
        if (old.isNotEmpty()) center.removePendingNotificationRequestsWithIdentifiers(old)
        for (r in items) {
            val content = UNMutableNotificationContent().apply {
                setTitle(r.title)
                setBody(r.body)
                setSound(UNNotificationSound.defaultSound)
            }
            val date = NSDate.dateWithTimeIntervalSince1970(r.atEpochSec.toDouble())
            val parts = NSCalendar.currentCalendar.components(
                NSCalendarUnitYear or NSCalendarUnitMonth or NSCalendarUnitDay or NSCalendarUnitHour or NSCalendarUnitMinute or NSCalendarUnitSecond, date,
            )
            val request = UNNotificationRequest.requestWithIdentifier(r.id, content, UNCalendarNotificationTrigger.triggerWithDateMatchingComponents(parts, false))
            suspendCancellableCoroutine<Unit> { k -> center.addNotificationRequest(request) { _ -> k.resume(Unit) } }
        }
    }

    override fun nowEpochSec(): Long = NSDate().timeIntervalSince1970.toLong()
}
