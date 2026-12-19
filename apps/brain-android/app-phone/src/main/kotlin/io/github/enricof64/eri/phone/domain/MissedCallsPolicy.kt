// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * `SHOW_MISSED_CALLS_NOTIFICATION` is a protected broadcast only Telecom may send, but the
 * receiver has to be exported for Telecom to reach it, so any app can fire the same action.
 * What the receiver must therefore do on its own:
 *  - react only while ERI Telefono holds the dialer role (Telecom sends it to the default dialer);
 *  - fire a "clear" / "call back" PendingIntent only when a system app created it, never one
 *    an arbitrary app packed into the extras.
 */
object MissedCallsPolicy {
    fun shouldShow(holdsDialerRole: Boolean): Boolean = holdsDialerRole

    /** [creatorIsSystemApp]: the PendingIntent's creator package is a system app. */
    fun trustPendingIntent(creatorIsSystemApp: Boolean): Boolean = creatorIsSystemApp
}
