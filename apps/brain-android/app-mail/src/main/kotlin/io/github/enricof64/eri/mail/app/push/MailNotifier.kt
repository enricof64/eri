// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.mail.app.MainActivity
import io.github.enricof64.eri.mail.app.R
import io.github.enricof64.eri.shared.push.ChannelImportance

/**
 * The «new mail» notification: a count, never a sender or a subject (the text is built here from the number, in the phone's language;
 * the server's own text is not shown), private on the lock screen with a generic public version. A new alert replaces the one before
 * (one id), so the drawer never fills up. The tap opens the app through an explicit component: no link of any kind is involved.
 */
object MailNotifier {
    private const val TAG = "MailPush"
    const val CHANNEL = "new_mail_v1"
    private const val NOTIFICATION_ID = 0x4d41494c

    fun createChannels(context: Context) {
        AppNotifications.createChannels(context, listOf(
            AppNotifications.Channel(CHANNEL, context.getString(R.string.channel_new_mail), context.getString(R.string.channel_new_mail_desc), ChannelImportance.DEFAULT),
        ))
    }

    fun canNotify(context: Context): Boolean = AppNotifications.canNotify(context)

    /** [count] null = the number is unknown: a plain «You have new mail». */
    fun show(context: Context, count: Int?) {
        if (!canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        val open = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pi = PendingIntent.getActivity(context, NOTIFICATION_ID, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val text = if (count != null) context.resources.getQuantityString(R.plurals.notif_new_mail_count, count, count) else context.getString(R.string.notif_new_mail_generic)
        val b = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(context.getString(R.string.notif_new_mail_title))
            .setContentText(text)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_EMAIL)
        AppNotifications.postLocked(context, NOTIFICATION_ID, b, TAG)
    }
}
