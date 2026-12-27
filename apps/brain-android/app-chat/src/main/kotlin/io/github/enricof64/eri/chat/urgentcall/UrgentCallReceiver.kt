// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** «Decline» on the ringing call and «Hang up» on the call in progress. Not exported: only this app's own notifications reach it. */
class UrgentCallReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val callId = intent.getStringExtra(UrgentCallManager.EXTRA_CALL_ID).orEmpty()
        when (intent.action) {
            ACTION_DECLINE -> UrgentCallManager.decline(context.applicationContext, callId)
            ACTION_HANGUP -> UrgentCallManager.hangUp(context.applicationContext, callId)
        }
    }

    companion object {
        const val ACTION_DECLINE = "io.github.enricof64.eri.chat.action.URGENT_CALL_DECLINE"
        const val ACTION_HANGUP = "io.github.enricof64.eri.chat.action.URGENT_CALL_HANGUP"
    }
}
