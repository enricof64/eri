// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.net.toUri
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.MainActivity
import io.github.enricof64.eri.tasks.R

/**
 * ERI Task's notifications from the server (SPEC §36.9): «Lista «Casa»: Bob
 * ha aggiunto «latte»». The tap opens the list — or the task — in ERI Task.
 */
object TasksNotifier {
    private const val TAG = "TasksPush"

    /** Both channels exist from the first start (visible in Android settings); names follow the language. */
    fun createChannels(context: Context) {
        AppNotifications.createChannels(context, TasksPushChannel.entries.map { ch ->
            val (name, desc) = when (ch) {
                TasksPushChannel.SHARED -> R.string.channel_shared to R.string.channel_shared_desc
                TasksPushChannel.REMINDERS -> R.string.channel_reminders to R.string.channel_reminders_desc
            }
            AppNotifications.Channel(ch.id, context.getString(name), context.getString(desc), ch.importance)
        })
    }

    fun hasPermission(context: Context): Boolean = AppNotifications.hasPermission(context)

    fun canNotify(context: Context): Boolean = AppNotifications.canNotify(context)

    fun openIntent(context: Context, link: String, profileId: String?): Intent =
        Intent(Intent.ACTION_VIEW, link.toUri(), context, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_PROFILE, profileId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)

    fun show(context: Context, msg: PushMessage, profileId: String?, profileName: String?) {
        if (!canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        val ch = TasksPushChannel.forMessage(msg.type)
        // only this app's own links: anything else opens the app
        val link = msg.deepLink?.takeIf { it.startsWith(TaskLink.ROOT) || CheckinLink.parse(it) != null } ?: TaskLink.ROOT
        val id = (msg.notificationId ?: link + msg.body).hashCode()
        val group = TasksNotifLogic.groupKey(link)
        val pi = PendingIntent.getActivity(context, id, openIntent(context, link, profileId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(context, ch.id)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(msg.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(msg.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(msg.body))
            .setSubText(profileName)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setGroup(group)
            .setCategory(if (ch == TasksPushChannel.REMINDERS) NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_SOCIAL)
            .setPriority(if (ch.importance == ChannelImportance.HIGH) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
        // what it stands for, so reading it on another device takes it out of the drawer (SPEC §775)
        AppNotifications.stamp(b, null, msg.notificationId)
        // a check-in: Sì / Rimanda answer from the notification, no app to open (SPEC §775)
        msg.checkin?.let { addCheckinActions(context, b, it, id, profileId) }
        AppNotifications.postLocked(context, id, b, TAG, fullOnLock = msg.fullOnLock)
        postSummary(context, ch, group, pi)
    }

    /**
     * The summary that folds a list's notifications into one stack. It carries no list name, no person and no task title
     * (only the app's name and a generic line), and alerts nothing itself: the children do.
     */
    private fun postSummary(context: Context, ch: TasksPushChannel, group: String, open: PendingIntent) {
        val b = NotificationCompat.Builder(context, ch.id)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText(context.getString(R.string.notif_group_summary))
            .setGroup(group)
            .setGroupSummary(true)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
            .setContentIntent(open)
            .setAutoCancel(true)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
        AppNotifications.post(context, TasksNotifLogic.summaryId(group), b, TAG)
    }

    /** One button per answer the server offers; a broadcast to [CheckinActionReceiver], never the lock screen's unlock (answering is harmless). */
    private fun addCheckinActions(context: Context, b: NotificationCompat.Builder, c: io.github.enricof64.eri.shared.push.CheckinPush, notifId: Int, profileId: String?) {
        c.actions.forEachIndexed { i, a ->
            val intent = Intent(context, CheckinActionReceiver::class.java)
                .putExtra(CheckinActionReceiver.EXTRA_ID, c.id)
                .putExtra(CheckinActionReceiver.EXTRA_ANSWER, a.id)
                .putExtra(CheckinActionReceiver.EXTRA_NOTIF, notifId)
                .putExtra(CheckinActionReceiver.EXTRA_PROFILE, profileId)
            // distinct request codes: Android merges PendingIntents that only differ in extras
            val pi = PendingIntent.getBroadcast(context, notifId + 10 + i, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            b.addAction(0, a.label, pi)
        }
    }
}
