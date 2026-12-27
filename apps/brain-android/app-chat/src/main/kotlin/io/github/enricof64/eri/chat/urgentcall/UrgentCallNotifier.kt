// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import io.github.enricof64.eri.chat.MainActivity
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.chat.push.ChatPushChannel

/**
 * The screens of the assistant's calls. A self-managed call has no system UI, so the ring is a call-style notification with a
 * full-screen intent: over the lock screen when Android allows it ([canUseFullScreen]), a heads-up card with Answer and Decline
 * when it does not. The text is only the assistant's name and the short reason the server sends (never private details).
 */
object UrgentCallNotifier {
    private const val TAG = "UrgentCall"
    const val CHANNEL = "urgent_call_v2"
    private const val CHANNEL_V1 = "urgent_call_v1"
    private const val ORB_ACCENT = 0xFFB3A6FF.toInt()

    fun createChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        val ch = NotificationChannel(CHANNEL, context.getString(R.string.urgent_call_channel), NotificationManager.IMPORTANCE_HIGH).apply {
            description = context.getString(R.string.urgent_call_channel_desc)
            setSound(
                RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
            )
            enableVibration(true)
            vibrationPattern = longArrayOf(0, 700, 500, 700, 500, 700)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            // honoured only when the person gave the app Do Not Disturb access; otherwise they switch «Override Do Not Disturb» on in the
            // channel's own settings (the Settings page opens them). The app never asks for the special access.
            setBypassDnd(true)
        }
        nm.deleteNotificationChannel(CHANNEL_V1)
        nm.createNotificationChannel(ch)
    }

    /** Whether Android lets this app open a full-screen screen over the lock screen (a special access since Android 14; true before). */
    fun canUseFullScreen(context: Context): Boolean =
        android.os.Build.VERSION.SDK_INT < 34 ||
            (context.getSystemService(NotificationManager::class.java)?.canUseFullScreenIntent() ?: false)

    private fun id(callId: String, kind: Int) = ((callId.hashCode() and 0x3fffffff) shl 1) or kind

    private fun idIncoming(callId: String) = id(callId, 0)
    private fun idOngoing(callId: String) = id(callId, 1)

    private fun flags() = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT

    private fun screen(context: Context, callId: String, action: String): PendingIntent =
        PendingIntent.getActivity(
            context, id(callId, 0) + action.hashCode(),
            Intent(context, UrgentCallActivity::class.java).setAction(action).putExtra(UrgentCallManager.EXTRA_CALL_ID, callId)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            flags(),
        )

    private fun broadcast(context: Context, callId: String, action: String): PendingIntent =
        PendingIntent.getBroadcast(
            context, id(callId, 0) + action.hashCode(),
            Intent(context, UrgentCallReceiver::class.java).setAction(action).putExtra(UrgentCallManager.EXTRA_CALL_ID, callId),
            flags(),
        )

    private fun voice(context: Context, profileId: String, seed: String): PendingIntent =
        PendingIntent.getActivity(context, seed.hashCode(), MainActivity.newChatIntent(context, profileId, voice = true, seedText = seed), flags())

    private fun person(name: String): Person = Person.Builder().setName(name).setImportant(true).setBot(true).setUri(UrgentCallDnd.personUri).build()

    /** The ringing call. [expiresAtMs] takes it off the screen by itself when the 90 seconds are up. */
    fun showIncoming(context: Context, callId: String, name: String, reason: String, expiresAtMs: Long) {
        if (!ChatNotifier.canNotify(context)) return
        createChannel(context)
        val remaining = expiresAtMs - System.currentTimeMillis()
        if (remaining <= 0) return
        val full = screen(context, callId, UrgentCallActivity.ACTION_SHOW)
        val caller = person(name)
        val b = NotificationCompat.Builder(context, CHANNEL)
            .addPerson(caller) // what Do Not Disturb reads to match «contacts» and «starred contacts»
            .setSmallIcon(R.drawable.ic_stat_chat)
            .setColor(ORB_ACCENT)
            .setContentTitle(name)
            .setContentText(context.getString(R.string.urgent_call_text, reason))
            .setStyle(
                NotificationCompat.CallStyle.forIncomingCall(
                    caller, broadcast(context, callId, UrgentCallReceiver.ACTION_DECLINE), screen(context, callId, UrgentCallActivity.ACTION_ANSWER),
                ),
            )
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setAutoCancel(false)
            .setContentIntent(full)
            .setTimeoutAfter(remaining)
        // always present: a call-style notification without a full-screen intent (or a foreground service) is refused by Android.
        // When the special access was revoked, the system shows the same notification as a heads-up card instead.
        b.setFullScreenIntent(full, true)
        post(context, idIncoming(callId), b.build())
    }

    /** The call in progress: Hang up, and a tap that opens the voice chat (the fallback when Android did not let the app open it by itself). */
    fun showOngoing(context: Context, callId: String, profileId: String, name: String, reason: String) {
        if (!ChatNotifier.canNotify(context)) return
        createChannel(context)
        val b = NotificationCompat.Builder(context, ChatPushChannel.OTHER.id)
            .setSmallIcon(R.drawable.ic_stat_chat)
            .setColor(ORB_ACCENT)
            .setContentTitle(name)
            .setContentText(context.getString(R.string.urgent_call_ongoing))
            // not CallStyle: that needs a foreground service for an ongoing call, and this app has none (Telecom keeps the call alive)
            .addAction(0, context.getString(R.string.urgent_call_hangup), broadcast(context, callId, UrgentCallReceiver.ACTION_HANGUP))
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setOngoing(true)
            .setUsesChronometer(true)
            .setWhen(System.currentTimeMillis())
            .setContentIntent(voice(context, profileId, context.getString(R.string.urgent_call_answer_seed, reason)))
        post(context, idOngoing(callId), b.build())
    }

    /** A ring nobody answered, for the person to see now (the server adds the chat message and its own notification after the retry). */
    fun showMissed(context: Context, callId: String, profileId: String, name: String, reason: String) {
        if (!ChatNotifier.canNotify(context)) return
        val b = NotificationCompat.Builder(context, ChatPushChannel.ANSWERS.id)
            .setSmallIcon(R.drawable.ic_stat_chat)
            .setColor(ORB_ACCENT)
            .setContentTitle(context.getString(R.string.urgent_call_missed_title, name))
            .setContentText(context.getString(R.string.urgent_call_text, reason))
            .setCategory(NotificationCompat.CATEGORY_MISSED_CALL)
            .setAutoCancel(true)
            .setContentIntent(voice(context, profileId, context.getString(R.string.urgent_call_callback_seed, reason)))
            .addAction(0, context.getString(R.string.urgent_call_callback), voice(context, profileId, context.getString(R.string.urgent_call_callback_seed, reason)))
        post(context, id(callId, 0) xor 0x20000000, b.build())
    }

    fun cancelIncoming(context: Context, callId: String) { NotificationManagerCompat.from(context).cancel(idIncoming(callId)) }

    fun cancelOngoing(context: Context, callId: String) { NotificationManagerCompat.from(context).cancel(idOngoing(callId)) }

    private fun post(context: Context, id: Int, n: Notification) {
        try {
            NotificationManagerCompat.from(context).notify(id, n)
        } catch (e: SecurityException) {
            Log.w(TAG, "notification refused: no permission")
        } catch (e: IllegalArgumentException) {
            Log.w(TAG, "notification refused by Android: ${e.message}")
        }
    }
}
