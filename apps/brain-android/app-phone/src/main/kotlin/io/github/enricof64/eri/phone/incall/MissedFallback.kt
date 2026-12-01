// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.incall

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.telecom.Call
import android.telecom.DisconnectCause

/**
 * A missed call must show a notification even when Telecom's own request
 * (ACTION_SHOW_MISSED_CALLS_NOTIFICATION, [MissedCallsReceiver]) does not reach us or comes
 * late. Telecom's broadcast stays the source of truth; a few seconds after an incoming call
 * ended unanswered, if no missed-call notification is on screen, this posts one on the same
 * id (so Telecom's later one simply replaces it). SPEC section 716.
 */
object MissedFallback {
    /** Telecom writes the call log and sends its broadcast within a moment of the call ending. */
    const val DELAY_MS = 4_000L

    fun isMissed(call: Call): Boolean = call.details.disconnectCause?.code == DisconnectCause.MISSED

    fun schedule(context: Context, number: String?) {
        Handler(Looper.getMainLooper()).postDelayed({
            kotlin.concurrent.thread(name = "eri-missed-fallback") {
                runCatching {
                    val plan = io.github.enricof64.eri.phone.domain.MissedFallbackPolicy.plan(
                        CallNotifications.missedShowing(context), unreadMissed(context)) ?: return@runCatching
                    CallNotifications.missed(context, plan.count, number.takeIf { plan.single },
                        if (plan.single) MissedCallsReceiver().lastMissedName(context) else null)
                }
            }
        }, DELAY_MS)
    }

    private fun unreadMissed(context: Context): Int = runCatching {
        context.contentResolver.query(android.provider.CallLog.Calls.CONTENT_URI, arrayOf(android.provider.CallLog.Calls._ID),
            "${android.provider.CallLog.Calls.TYPE} = ? AND ${android.provider.CallLog.Calls.NEW} = 1",
            arrayOf(android.provider.CallLog.Calls.MISSED_TYPE.toString()), null)?.use { it.count } ?: 0
    }.getOrDefault(0)
}
