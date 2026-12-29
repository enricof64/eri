// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.push

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationManagerCompat
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.data.PrefsSeenStore
import kotlinx.coroutines.launch

/**
 * «Mark read» on a conversation notification: the conversation's unread dot goes away on this phone, the server's seen cursor is told
 * (best effort), and the notification leaves the drawer. No app opens. Not exported: only our PendingIntent starts it.
 */
class ChatMarkReadReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(EXTRA_CONVERSATION)?.takeIf { ID.matches(it) } ?: return
        val profile = intent.getStringExtra(EXTRA_PROFILE)
        val notif = intent.getIntExtra(EXTRA_NOTIF, 0)
        val at = System.currentTimeMillis() / 1000.0
        if (profile != null) PrefsSeenStore(context, profile).markSeen(id, at)
        NotificationManagerCompat.from(context).cancel(notif)
        val pending = goAsync()
        val app = context.applicationContext.chatContainer
        app.appScope.launch {
            try {
                app.repository.history().markSeen(id, at)
            } catch (e: Exception) {
                Log.w(TAG, "seen cursor not sent: ${e.message}")
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        const val EXTRA_CONVERSATION = "conversation_id"
        const val EXTRA_PROFILE = "profile_id"
        const val EXTRA_NOTIF = "notification_id"
        private const val TAG = "ChatPush"
        /** Conversation ids are hex ids; anything else is not ours. */
        private val ID = Regex("^[A-Za-z0-9_-]{1,64}$")
    }
}
