// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.push

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationManagerCompat
import io.github.enricof64.eri.notes.notesContainer
import io.github.enricof64.eri.shared.net.PersonPrefsApi
import kotlinx.coroutines.launch

/**
 * «In 1 h» on a note-reminder notification: a new reminder for the same note one hour from now (server side), then the notification goes
 * away. No app opens. It uses the profile that RECEIVED the push. If the call does not get through the notification stays, so the person
 * can press again. Not exported: only our PendingIntent starts it.
 */
class NoteSnoozeReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val noteId = intent.getLongExtra(EXTRA_NOTE, 0L).takeIf { it > 0 } ?: return
        val title = intent.getStringExtra(EXTRA_TITLE).orEmpty().take(200)
        val notif = intent.getIntExtra(EXTRA_NOTIF, 0)
        val profileId = intent.getStringExtra(EXTRA_PROFILE)
        val pending = goAsync()
        val app = context.applicationContext.notesContainer
        app.scope.launch {
            try {
                val st = app.profiles.state.value
                val p = st.profiles.firstOrNull { it.id == profileId } ?: if (profileId == null) st.active else null
                val token = p?.let { app.profiles.token(it.id) }
                if (p == null || token == null) {
                    Log.w(TAG, "snooze: no profile or token")
                } else {
                    PersonPrefsApi(p.serverUrl, token, app.http).addNoteReminder(noteId, title, NotesSnooze.at(System.currentTimeMillis() / 1000))
                    NotificationManagerCompat.from(context).cancel(notif)
                }
            } catch (e: Exception) {
                Log.w(TAG, "snooze not sent: ${e.message}")
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        const val EXTRA_NOTE = "note_id"
        const val EXTRA_TITLE = "note_title"
        const val EXTRA_NOTIF = "note_notif"
        const val EXTRA_PROFILE = "note_profile"
        private const val TAG = "NotesPush"
    }
}
