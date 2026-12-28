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
import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.shared.nav.MailLink
import io.github.enricof64.eri.shared.push.ChannelImportance

/**
 * The «new mail» notifications. The server's push is only a wake-up (a count and an opaque mailbox id, never a sender or a subject).
 * Two forms: [show], a count in the phone's own words (no preview: the setting is off, or the preview could not be fetched), and
 * [showPreviews], one notification per conversation built HERE from the phone's own request to the server (sender, subject, first line),
 * grouped per mailbox, with Mark read and Archive. Both are private on the lock screen with a generic public version. A new alert
 * replaces the one before (stable ids), so the drawer never fills up.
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

    /** One channel per mailbox, created on first use: Android's own settings page then has a sound and a mute for each mailbox. */
    private fun ensureMailboxChannel(context: Context, mailbox: String, label: String): String {
        val id = MailPreviewLogic.channelId(mailbox)
        AppNotifications.createChannels(context, listOf(
            AppNotifications.Channel(id, label.ifBlank { context.getString(R.string.channel_new_mail) }, context.getString(R.string.channel_mailbox_desc), ChannelImportance.DEFAULT),
        ))
        return id
    }

    private fun openMessage(context: Context, link: MailLink, requestCode: Int): PendingIntent {
        val i = Intent(Intent.ACTION_VIEW, android.net.Uri.parse(link.toUri()), context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        return PendingIntent.getActivity(context, requestCode, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    private fun actionIntent(context: Context, action: String, mailbox: String, cid: String, requestCode: Int): PendingIntent {
        val i = Intent(context, MailActionReceiver::class.java).setAction(action)
            .putExtra(MailActionReceiver.EXTRA_MAILBOX, mailbox).putExtra(MailActionReceiver.EXTRA_CID, cid)
        return PendingIntent.getBroadcast(context, requestCode, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    /**
     * One notification per conversation of [mailbox] ([items], already picked by [MailPreviewLogic.pick]) plus a summary that groups them.
     * [more] = how many unread mails are not listed. The tap opens that conversation (a quick Reply from the notification is not offered: the composer opens from the message).
     */
    fun showPreviews(context: Context, mailbox: String, mailboxLabel: String, items: List<ConversationItem>, more: Int, canWrite: Boolean) {
        if (!canNotify(context) || items.isEmpty()) return
        val channel = ensureMailboxChannel(context, mailbox, mailboxLabel)
        val group = MailPreviewLogic.groupKey(mailbox)
        val noSubject = context.getString(R.string.notif_no_subject)
        items.forEach { item ->
            val rc = MailPreviewLogic.notificationId(mailbox, item.cid)
            val sender = MailPreviewLogic.sender(item).ifBlank { context.getString(R.string.notif_unknown_sender) }
            val subject = MailPreviewLogic.subject(item, noSubject)
            val line = MailPreviewLogic.snippet(item)
            val b = NotificationCompat.Builder(context, channel)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(sender)
                .setContentText(subject)
                .setStyle(NotificationCompat.BigTextStyle().bigText(if (line.isBlank()) subject else "$subject\n$line"))
                .setSubText(mailboxLabel.takeIf { it.isNotBlank() })
                .setContentIntent(openMessage(context, MailLink(mailbox, item.cid), rc))
                .setAutoCancel(true)
                .setOnlyAlertOnce(true)
                .setGroup(group)
                .setCategory(NotificationCompat.CATEGORY_EMAIL)
            if (canWrite) {
                b.addAction(0, context.getString(R.string.notif_action_read), actionIntent(context, MailActionReceiver.ACTION_READ, mailbox, item.cid, rc))
                b.addAction(0, context.getString(R.string.notif_action_archive), actionIntent(context, MailActionReceiver.ACTION_ARCHIVE, mailbox, item.cid, rc + 1))
            }
            AppNotifications.postLocked(context, rc, b, TAG)
        }
        val total = items.size + more
        val summary = NotificationCompat.Builder(context, channel)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(context.getString(R.string.notif_new_mail_title))
            .setContentText(context.resources.getQuantityString(R.plurals.notif_new_mail_count, total, total))
            .setSubText(mailboxLabel.takeIf { it.isNotBlank() })
            .setContentIntent(openMessage(context, MailLink(mailbox), MailPreviewLogic.summaryId(mailbox)))
            .setAutoCancel(true)
            .setGroup(group)
            .setGroupSummary(true)
            .setCategory(NotificationCompat.CATEGORY_EMAIL)
        AppNotifications.postLocked(context, MailPreviewLogic.summaryId(mailbox), summary, TAG)
    }
}
