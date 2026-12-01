// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.push

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationManagerCompat
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.push.CheckinPush
import io.github.enricof64.eri.tasks.tasksContainer
import kotlinx.coroutines.launch

/**
 * The «Sì» / «Rimanda» buttons of a check-in notification (SPEC §775): the answer goes to the server with the
 * profile that RECEIVED the push, then the notification goes away. No app opens. If the call does not get through
 * the notification stays, so the person can press again. Not exported: only our PendingIntent starts it.
 */
class CheckinActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(EXTRA_ID)?.takeIf { ID.matches(it) } ?: return
        val answer = intent.getStringExtra(EXTRA_ANSWER)?.takeIf { it in CheckinPush.ANSWERS } ?: return
        val notif = intent.getIntExtra(EXTRA_NOTIF, 0)
        val profileId = intent.getStringExtra(EXTRA_PROFILE)
        val pending = goAsync()
        val app = context.applicationContext.tasksContainer
        app.scope.launch {
            try {
                val st = app.profiles.state.value
                val p = st.profiles.firstOrNull { it.id == profileId } ?: if (profileId == null) st.active else null
                val token = p?.let { app.profiles.token(it.id) }
                if (p == null || token == null) {
                    Log.w(TAG, "check-in answer: no profile or token")
                } else {
                    BrainApi(p.serverUrl, token, app.http).answerCheckin(id, answer)
                    NotificationManagerCompat.from(context).cancel(notif)
                }
            } catch (e: Exception) {
                Log.w(TAG, "check-in answer not sent: ${e.message}")
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        const val EXTRA_ID = "checkin_id"
        const val EXTRA_ANSWER = "checkin_answer"
        const val EXTRA_NOTIF = "checkin_notif"
        const val EXTRA_PROFILE = "checkin_profile"
        private const val TAG = "TasksPush"
        private val ID = Regex("^[A-Za-z0-9_-]{1,32}$")
    }
}
