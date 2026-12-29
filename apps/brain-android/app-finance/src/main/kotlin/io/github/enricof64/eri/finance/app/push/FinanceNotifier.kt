// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.finance.app.MainActivity
import io.github.enricof64.eri.finance.app.R
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.PushMessage

/**
 * ERI Finance's notifications: one channel per kind (budget, tax deadline, sync problem), one notification per kind that a newer one
 * replaces, text written here from a kind and a count (nothing financial comes from the server). The tap opens the app, which asks for
 * the lock first: the notification carries no way around it (the intent has no data and no extra).
 */
object FinanceNotifier {
    private const val TAG = "FinancePush"

    fun createChannels(context: Context) {
        AppNotifications.createChannels(context, FinanceAlertKind.entries.map { k ->
            val (name, desc) = when (k) {
                FinanceAlertKind.BUDGET -> R.string.channel_budget to R.string.channel_budget_desc
                FinanceAlertKind.TAX -> R.string.channel_tax to R.string.channel_tax_desc
                FinanceAlertKind.SYNC -> R.string.channel_sync to R.string.channel_sync_desc
            }
            AppNotifications.Channel(k.channelId, context.getString(name), context.getString(desc),
                if (k == FinanceAlertKind.SYNC) ChannelImportance.DEFAULT else ChannelImportance.HIGH)
        })
    }

    fun canNotify(context: Context): Boolean = AppNotifications.canNotify(context)

    fun show(context: Context, msg: PushMessage) {
        val kind = FinanceAlertKind.of(msg.deepLink)
        if (kind == null) {
            Log.i(TAG, "push without a known kind ignored")
            return
        }
        if (!canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        val n = FinanceAlertKind.count(msg.body)
        val title = context.getString(when (kind) {
            FinanceAlertKind.BUDGET -> R.string.notif_budget_title
            FinanceAlertKind.TAX -> R.string.notif_tax_title
            FinanceAlertKind.SYNC -> R.string.notif_sync_title
        })
        val text = n?.let { context.resources.getQuantityString(R.plurals.notif_count, it, it) } ?: context.getString(R.string.notif_generic)
        val id = kind.path.hashCode()
        val open = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pi = PendingIntent.getActivity(context, id, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(context, kind.channelId)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(text)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setGroup("eri.finance")
            .setCategory(if (kind == FinanceAlertKind.SYNC) NotificationCompat.CATEGORY_STATUS else NotificationCompat.CATEGORY_REMINDER)
        AppNotifications.postLocked(context, id, b, TAG)
    }
}
