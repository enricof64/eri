// SPDX-License-Identifier: AGPL-3.0-only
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
        AppNotifications.createChannels(context, listOf(AppNotifications.Channel(NotesPushChannel.ID,
            context.getString(R.string.channel_notes), context.getString(R.string.channel_notes_desc), ChannelImportance.DEFAULT)))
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
        val b = NotificationCompat.Builder(context, NotesPushChannel.ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(msg.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(msg.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(msg.body))
            .setSubText(profileName)
            .setContentIntent(pi)
            .setAutoCancel(true)
        // what it stands for, so reading it on another device takes it out of the drawer (SPEC §775)
        AppNotifications.stamp(b, null, msg.notificationId)
        AppNotifications.postLocked(context, id, b, TAG, fullOnLock = msg.fullOnLock)
    }
}
