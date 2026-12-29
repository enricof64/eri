// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.net.toUri
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.notes.MainActivity
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.PushMessage

/** ERI Note's notifications from the server (SPEC §185). The tap opens the note, or the app. */
object NotesNotifier {
    private const val TAG = "NotesPush"

    /** The channel exists from the first start (visible in Android settings); its name follows the language. */
    fun createChannels(context: Context) {
        AppNotifications.createChannels(context, NotesPushChannel.entries.map { ch ->
            val (name, desc) = when (ch) {
                NotesPushChannel.NOTES -> R.string.channel_notes to R.string.channel_notes_desc
                NotesPushChannel.REMINDERS -> R.string.channel_note_reminders to R.string.channel_note_reminders_desc
            }
            AppNotifications.Channel(ch.id, context.getString(name), context.getString(desc), ch.importance)
        })
    }

    fun hasPermission(context: Context): Boolean = AppNotifications.hasPermission(context)

    fun canNotify(context: Context): Boolean = AppNotifications.canNotify(context)

    fun show(context: Context, msg: PushMessage, profileId: String?, profileName: String?) {
        if (!canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        // only this app's own links: anything else opens the app
        val link = msg.deepLink?.takeIf { NoteLink.parse(it) != null } ?: NoteLink.ROOT
        val id = (msg.notificationId ?: link + msg.body).hashCode()
        val open = Intent(Intent.ACTION_VIEW, link.toUri(), context, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_PROFILE, profileId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pi = PendingIntent.getActivity(context, id, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val ch = NotesPushChannel.forMessage(msg.type)
        val b = NotificationCompat.Builder(context, ch.id)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(msg.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(msg.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(msg.body))
            .setSubText(profileName)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setCategory(if (ch == NotesPushChannel.REMINDERS) NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_RECOMMENDATION)
            .setPriority(if (ch.importance == ChannelImportance.HIGH) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
        // a reminder of one note: «Remind me in 1 h» answers from the notification (a broadcast to our own receiver, no app opens)
        val noteId = NoteLink.parse(link)?.remoteId
        if (ch == NotesPushChannel.REMINDERS && noteId != null) {
            val snooze = Intent(context, NoteSnoozeReceiver::class.java)
                .putExtra(NoteSnoozeReceiver.EXTRA_NOTE, noteId)
                .putExtra(NoteSnoozeReceiver.EXTRA_TITLE, msg.body.take(200))
                .putExtra(NoteSnoozeReceiver.EXTRA_NOTIF, id)
                .putExtra(NoteSnoozeReceiver.EXTRA_PROFILE, profileId)
            b.addAction(0, context.getString(R.string.notif_snooze_hour),
                PendingIntent.getBroadcast(context, id + 1, snooze, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        }
        // what it stands for, so reading it on another device takes it out of the drawer (SPEC §775)
        AppNotifications.stamp(b, null, msg.notificationId)
        AppNotifications.postLocked(context, id, b, TAG, fullOnLock = msg.fullOnLock)
    }
}
