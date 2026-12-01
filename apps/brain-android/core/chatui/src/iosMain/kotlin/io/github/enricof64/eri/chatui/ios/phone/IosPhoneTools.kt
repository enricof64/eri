// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.ios.phone

import io.github.enricof64.eri.chatui.phone.ChatDeviceTools
import io.github.enricof64.eri.chatui.phone.DeviceOutcome
import io.github.enricof64.eri.chatui.phone.PhoneTimerTool
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.phone_location_notice_denied
import io.github.enricof64.eri.chatui.resources.phone_location_notice_services_off
import io.github.enricof64.eri.chatui.resources.phone_location_notice_timeout
import io.github.enricof64.eri.chatui.resources.phone_timer_label
import io.github.enricof64.eri.chatui.resources.phone_timer_notice_denied
import io.github.enricof64.eri.chatui.resources.phone_timer_notice_failed
import io.github.enricof64.eri.chatui.resources.phone_timer_notification_done
import io.github.enricof64.eri.shared.device.CurrentLocationTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.PhoneLocationReader
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.json.JsonObject
import org.jetbrains.compose.resources.getString
import platform.Foundation.NSDate
import platform.Foundation.NSError
import platform.Foundation.timeIntervalSince1970
import platform.UIKit.UIApplication
import platform.UIKit.UIApplicationState
import platform.UserNotifications.UNAuthorizationOptionAlert
import platform.UserNotifications.UNAuthorizationOptionSound
import platform.UserNotifications.UNAuthorizationStatusDenied
import platform.UserNotifications.UNAuthorizationStatusNotDetermined
import platform.UserNotifications.UNMutableNotificationContent
import platform.UserNotifications.UNNotification
import platform.UserNotifications.UNNotificationPresentationOptionBanner
import platform.UserNotifications.UNNotificationPresentationOptionSound
import platform.UserNotifications.UNNotificationPresentationOptions
import platform.UserNotifications.UNNotificationRequest
import platform.UserNotifications.UNNotificationSound
import platform.UserNotifications.UNTimeIntervalNotificationTrigger
import platform.UserNotifications.UNUserNotificationCenter
import platform.UserNotifications.UNUserNotificationCenterDelegateProtocol
import platform.darwin.NSObject
import kotlin.coroutines.resume

/**
 * The phone side of ERI Chat's device tools on iOS (SPEC §33, §40, §400): `set_timer` as a local notification (no entitlement, works with
 * the app in the background or closed) and `current_location` over CoreLocation. Nothing here needs the paid developer account.
 *
 * One alarm only (§33): an answer `ok` tells the server not to push, so it is given only after the system accepted the request.
 */
@OptIn(ExperimentalForeignApi::class)
class IosPhoneTools : ChatDeviceTools {
    private val center = UNUserNotificationCenter.currentNotificationCenter()
    private val location = IosLocationSource()
    private val locationTool = CurrentLocationTool(
        reader = PhoneLocationReader(location, nowMs = { (NSDate().timeIntervalSince1970 * 1000).toLong() }),
        enabled = { true }, // the system permission is the switch on iOS (Settings › ERI Chat › Location)
        foreground = { UIApplication.sharedApplication.applicationState == UIApplicationState.UIApplicationStateActive },
        ensurePermission = { location.ensure() == LocationAccess.GRANTED },
    )

    init { IosNotificationPresenterHolder.install(center) }

    override val specs = listOf(PhoneTimerTool.SPEC, locationTool.spec())

    override suspend fun run(name: String, args: JsonObject): DeviceOutcome = when (name) {
        PhoneTimerTool.NAME -> setTimer(args)
        locationTool.name -> locate(args)
        else -> DeviceOutcome.fail("unsupported")
    }

    override fun cancelTimer(timerId: String) {
        val id = listOf(identifier(timerId))
        center.removePendingNotificationRequestsWithIdentifiers(id)
        center.removeDeliveredNotificationsWithIdentifiers(id)
    }

    // ── timer ──

    private suspend fun setTimer(args: JsonObject): DeviceOutcome {
        val req = PhoneTimerTool.parse(args) ?: return DeviceOutcome.fail("invalid_args: seconds must be 1..${PhoneTimerTool.MAX_SECONDS}")
        if (!notificationsAllowed()) {
            // the server pushes instead (§33.1): no timer is set here, and the person is told how to turn it on
            return DeviceOutcome.fail(
                "permission_required[notifications]: notifications are off for ERI Chat on this iPhone; the timer was not set. " +
                    "Tell the user to turn them on in Settings > Notifications > ERI Chat and ask again.",
                notice = getString(Res.string.phone_timer_notice_denied),
            )
        }
        val content = UNMutableNotificationContent().apply {
            setTitle(req.label ?: getString(Res.string.phone_timer_label))
            setBody(getString(Res.string.phone_timer_notification_done))
            setSound(UNNotificationSound.defaultSound)
        }
        val trigger = UNTimeIntervalNotificationTrigger.triggerWithTimeInterval(req.seconds.toDouble(), repeats = false)
        val request = UNNotificationRequest.requestWithIdentifier(identifier(req.timerId ?: "local-${NSDate().timeIntervalSince1970}"), content, trigger)
        val error = suspendCancellableCoroutine<NSError?> { k -> center.addNotificationRequest(request) { err -> if (k.isActive) k.resume(err) } }
        return if (error == null) DeviceOutcome.ok()
        else DeviceOutcome.fail("failed: the system refused the notification (${error.localizedDescription})", notice = getString(Res.string.phone_timer_notice_failed))
    }

    /** Asks once (alert + sound); a refusal or an earlier «Don't allow» is final until the person changes it in Settings. */
    private suspend fun notificationsAllowed(): Boolean {
        val status = suspendCancellableCoroutine<Long> { k -> center.getNotificationSettingsWithCompletionHandler { s -> if (k.isActive) k.resume(s?.authorizationStatus ?: UNAuthorizationStatusDenied) } }
        if (status == UNAuthorizationStatusDenied) return false
        if (status != UNAuthorizationStatusNotDetermined) return true
        return suspendCancellableCoroutine { k ->
            center.requestAuthorizationWithOptions(UNAuthorizationOptionAlert or UNAuthorizationOptionSound) { ok, _ -> if (k.isActive) k.resume(ok) }
        }
    }

    private fun identifier(timerId: String) = "eri.timer.$timerId"

    // ── location ──

    private suspend fun locate(args: JsonObject): DeviceOutcome {
        // iOS never asks twice: when it was refused, say where to change it (Android's «Allow» chip does not exist here)
        val before = location.access()
        val denied = before == LocationAccess.DENIED || before == LocationAccess.RESTRICTED || before == LocationAccess.SERVICES_OFF
        if (denied) return refused(before)
        val r = locationTool.execute(args)
        if (r.ok) return DeviceOutcome.ok(r.result)
        // permission asked just now and refused
        val after = location.access()
        if (after == LocationAccess.DENIED || after == LocationAccess.RESTRICTED) return refused(after)
        val timeout = r.error?.startsWith(PhoneLocationReader.TIMEOUT) == true
        return DeviceOutcome.fail(r.error ?: "failed", r.result, notice = if (timeout) getString(Res.string.phone_location_notice_timeout) else null)
    }

    private suspend fun refused(a: LocationAccess): DeviceOutcome {
        val services = a == LocationAccess.SERVICES_OFF
        val where = if (services) "Settings > Privacy and Security > Location Services" else "Settings > ERI Chat > Location"
        val r = DeviceErrors.result(
            DeviceErrors.PERMISSION_REQUIRED,
            "the user has not allowed location for ERI Chat on this iPhone, so the position could not be read. Tell them to turn it on in $where and ask again.",
            "location",
        )
        return DeviceOutcome.fail(r.error ?: "permission_required[location]", r.result,
            notice = getString(if (services) Res.string.phone_location_notice_services_off else Res.string.phone_location_notice_denied))
    }
}

/**
 * Shows a notification that arrives while the app is open (a timer that ends in the chat is the common case): iOS silences them by
 * default. The center's delegate is weak, so the object is held here for the life of the process.
 */
@OptIn(ExperimentalForeignApi::class)
internal class IosNotificationPresenter : NSObject(), UNUserNotificationCenterDelegateProtocol {
    override fun userNotificationCenter(
        center: UNUserNotificationCenter,
        willPresentNotification: UNNotification,
        withCompletionHandler: (UNNotificationPresentationOptions) -> Unit,
    ) {
        withCompletionHandler(UNNotificationPresentationOptionBanner or UNNotificationPresentationOptionSound)
    }
}

/** Holds the one presenter: the center keeps its delegate weakly. A plain object (a companion of an NSObject subclass cannot have fields). */
internal object IosNotificationPresenterHolder {
    private var held: IosNotificationPresenter? = null

    fun install(center: UNUserNotificationCenter) {
        if (held != null || center.delegate != null) return
        val p = IosNotificationPresenter()
        held = p
        center.delegate = p
    }
}
