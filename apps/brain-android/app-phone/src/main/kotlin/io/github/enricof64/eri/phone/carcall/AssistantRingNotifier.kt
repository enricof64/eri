// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.assistantcall.AssistantCallActivity
import io.github.enricof64.eri.shared.model.AssistantNames

/**
 * The screens of the assistant's incoming call. A self-managed call has no system UI, so the ring is a call-style notification with a
 * full-screen intent: over the lock screen when Android allows it, a heads-up card with Answer and Decline when it does not. The text
 * is only the assistant's name and the short reason the server sends. The channel does NOT bypass Do Not Disturb: the phone's own
 * rules decide (SPEC 1006.2).
 */
object AssistantRingNotifier {
    private const val TAG = "EriCarCall"
    const val CHANNEL = "assistant_ring"
    private const val CHANNEL_MISSED = "assistant_missed"
    private const val ORB_ACCENT = 0xFFB3A6FF.toInt()
    const val ACTION_SHOW = "io.github.enricof64.eri.phone.action.ASSISTANT_RING_SHOW"
    const val ACTION_ANSWER = "io.github.enricof64.eri.phone.action.ASSISTANT_RING_ANSWER"
    const val ACTION_DECLINE = "io.github.enricof64.eri.phone.action.ASSISTANT_RING_DECLINE"

    fun canNotify(ctx: Context): Boolean =
        NotificationManagerCompat.from(ctx).areNotificationsEnabled() &&
            (android.os.Build.VERSION.SDK_INT < 33 || ctx.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED)

    private fun channels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, ctx.getString(R.string.assistant_ring_channel), NotificationManager.IMPORTANCE_HIGH).apply {
                setSound(
                    RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
                    AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
                )
                enableVibration(true)
                vibrationPattern = longArrayOf(0, 700, 500, 700, 500, 700)
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            },
        )
        nm.createNotificationChannel(NotificationChannel(CHANNEL_MISSED, ctx.getString(R.string.assistant_missed_channel), NotificationManager.IMPORTANCE_DEFAULT))
    }

    private fun id(callId: String, kind: Int) = ((callId.hashCode() and 0x3fffffff) shl 1) or kind
    private fun flags() = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT

    private fun screen(ctx: Context, callId: String, action: String): PendingIntent = PendingIntent.getActivity(
        ctx, id(callId, 0) + action.hashCode(),
        Intent(ctx, AssistantRingActivity::class.java).setAction(action).putExtra(AssistantCarCall.EXTRA_CALL_ID, callId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        flags(),
    )

    fun showIncoming(ctx: Context, callId: String, name: String, reason: String, expiresAtMs: Long) {
        if (!canNotify(ctx)) return
        channels(ctx)
        val remaining = expiresAtMs - System.currentTimeMillis()
        if (remaining <= 0) return
        val label = AssistantNames.isolate(name)
        val full = screen(ctx, callId, ACTION_SHOW)
        val caller = Person.Builder().setName(label).setImportant(true).setBot(true).build()
        val b = NotificationCompat.Builder(ctx, CHANNEL)
            .addPerson(caller)
            .setSmallIcon(R.drawable.ic_stat_call)
            .setColor(ORB_ACCENT)
            .setContentTitle(label)
            .setContentText(if (reason.isBlank()) ctx.getString(R.string.assistant_ring_calling) else ctx.getString(R.string.assistant_ring_reason, reason))
            .setStyle(NotificationCompat.CallStyle.forIncomingCall(caller, screen(ctx, callId, ACTION_DECLINE), screen(ctx, callId, ACTION_ANSWER)))
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOngoing(true).setAutoCancel(false)
            .setContentIntent(full)
            .setTimeoutAfter(remaining)
        // always present: a call-style notification without a full-screen intent is refused by Android; with the special access revoked the
        // system shows it as a heads-up card instead
        b.setFullScreenIntent(full, true)
        post(ctx, id(callId, 0), b.build())
    }

    /** A ring nobody answered, for the person to see now; the tap calls the assistant back (the in-app call screen). */
    fun showMissed(ctx: Context, callId: String, name: String, reason: String) {
        if (!canNotify(ctx)) return
        channels(ctx)
        val label = AssistantNames.isolate(name)
        val back = PendingIntent.getActivity(ctx, id(callId, 1), Intent(ctx, AssistantCallActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), flags())
        val b = NotificationCompat.Builder(ctx, CHANNEL_MISSED)
            .setSmallIcon(R.drawable.ic_stat_call).setColor(ORB_ACCENT)
            .setContentTitle(ctx.getString(R.string.assistant_missed_title, label))
            .setContentText(if (reason.isBlank()) ctx.getString(R.string.assistant_ring_calling) else ctx.getString(R.string.assistant_ring_reason, reason))
            .setCategory(NotificationCompat.CATEGORY_MISSED_CALL).setAutoCancel(true)
            .setContentIntent(back)
            .addAction(0, ctx.getString(R.string.assistant_callback), back)
        post(ctx, id(callId, 1) xor 0x20000000, b.build())
    }

    fun cancelIncoming(ctx: Context, callId: String) { NotificationManagerCompat.from(ctx).cancel(id(callId, 0)) }

    private fun post(ctx: Context, id: Int, n: Notification) {
        try { NotificationManagerCompat.from(ctx).notify(id, n) }
        catch (e: SecurityException) { Log.w(TAG, "notification refused: no permission") }
        catch (e: IllegalArgumentException) { Log.w(TAG, "notification refused by Android: ${e.message}") }
    }
}
