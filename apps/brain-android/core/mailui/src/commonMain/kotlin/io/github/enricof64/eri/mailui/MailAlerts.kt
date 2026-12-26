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

    /** The periodic background check is on. */
    val syncOn: StateFlow<Boolean>
    fun setSync(on: Boolean)

    /** The settings screen opened: re-read the state (permission, registration). */
    fun refresh() {}
}
