// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import kotlinx.coroutines.flow.StateFlow

/** What the line under the «Notify me of new mail» switch says. */
enum class MailAlertStatus { NONE, OK, PENDING, NO_DISTRIBUTOR, DENIED, ERROR }

/**
 * What the Android host offers under «New mail» in Settings (alerts through UnifiedPush and the periodic check). The shared screens only
 * draw it and call it; the host owns the permission, the distributor and the scheduling. `null` in [MailAppEnv.alerts] = no such section
 * (iOS, the demo, tests).
 */
interface MailAlerts {
    /** The person switched push alerts on. */
    val pushOn: StateFlow<Boolean>
    val pushStatus: StateFlow<MailAlertStatus>
    fun setPush(on: Boolean)

    /**
     * The person switched the alert on but the system refused (or had already refused) the notification permission, so the switch stayed
     * off: the screen says why and offers [openNotificationSettings]. Cleared when the switch goes off or notifications are allowed.
     */
    val permissionBlocked: StateFlow<Boolean>

    /** Opens the system page where this app's notifications are allowed. */
    fun openNotificationSettings()

    /** Show the sender, the subject and the first line in the notification (a local choice of this phone); off = a count only. */
    val previewOn: StateFlow<Boolean> get() = NO_PREVIEW
    fun setPreview(on: Boolean) {}

    /** The periodic background check is on. */
    val syncOn: StateFlow<Boolean>
    fun setSync(on: Boolean)

    /** The settings screen opened: re-read the state (permission, registration). */
    fun refresh() {}
}

private val NO_PREVIEW: StateFlow<Boolean> = kotlinx.coroutines.flow.MutableStateFlow(false)
