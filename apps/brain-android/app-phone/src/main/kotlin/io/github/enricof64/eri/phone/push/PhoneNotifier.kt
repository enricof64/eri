// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.phone.MainActivity
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.PushMessage

/**
 * What the server tells ERI Phone besides the assistant's incoming call (that one is [PhonePushService.onAssistantCall]): the notes of
 * the calls it processed («Call with … saved», «Call … could not be processed»). They belong to this app, not to ERI Brain. The tap
 * opens the Recents list; missed calls and their «Call back» button are the app's own local notifications (`CallNotifications`).
 */
object PhoneNotifier {
    private const val TAG = "PhonePush"
    const val CHANNEL = "call_notes_v1"

    fun createChannels(context: Context) {
        AppNotifications.createChannels(context, listOf(
            AppNotifications.Channel(CHANNEL, context.getString(R.string.ch_call_notes), context.getString(R.string.ch_call_notes_desc), ChannelImportance.DEFAULT),
        ))
    }

    /** Only this app's own screen: anything the server links, the tap opens Recents. */
    fun openIntent(context: Context): Intent =
        Intent(context, MainActivity::class.java).setAction(MainActivity.ACTION_RECENTS)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)

    fun show(context: Context, msg: PushMessage, profileName: String?) {
        if (!AppNotifications.canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        if (msg.title.isBlank() && msg.body.isBlank()) return
        val id = (msg.notificationId ?: (msg.title + msg.body)).hashCode()
        val pi = PendingIntent.getActivity(context, id, openIntent(context), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_call)
            .setContentTitle(msg.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(msg.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(msg.body))
            .setSubText(profileName)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
        // what it stands for, so reading it on another device takes it out of the drawer
        AppNotifications.stamp(b, null, msg.notificationId)
        // call notes carry the person's own words: generic on the lock screen, the real text once unlocked
        AppNotifications.postLocked(context, id, b, TAG, fullOnLock = msg.fullOnLock)
    }
}
