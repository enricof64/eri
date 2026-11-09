package io.github.enricof64.eri.phone.incall

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.telecom.TelecomManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import io.github.enricof64.eri.phone.MainActivity
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi

/**
 * The call notifications of the default dialer (P2, SPEC §189.9): the incoming call
 * (CallStyle with a full-screen intent: the lock screen opens the in-call screen), the
 * ongoing call (back to the screen, «Termina»), missed calls (Telecom asks the default
 * dialer to show them). Telecom plays the ringtone (IN_CALL_SERVICE_RINGING = false), so
 * the incoming channel is silent and never doubles it.
 */
object CallNotifications {
    const val CH_INCOMING = "calls_incoming"
    const val CH_ONGOING = "calls_ongoing"
    const val CH_MISSED = "calls_missed"
    const val CH_SCREENING = "calls_screening"
    private const val ID_CALL = 4101
    private const val ID_MISSED = 4102
    const val ID_SCREENING = 4103

    fun channels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannels(listOf(
            NotificationChannel(CH_INCOMING, context.getString(R.string.ch_incoming), NotificationManager.IMPORTANCE_HIGH).apply {
                setSound(null, null); enableVibration(false)
            },
            NotificationChannel(CH_ONGOING, context.getString(R.string.ch_ongoing), NotificationManager.IMPORTANCE_LOW),
            NotificationChannel(CH_MISSED, context.getString(R.string.ch_missed), NotificationManager.IMPORTANCE_DEFAULT),
            NotificationChannel(CH_SCREENING, context.getString(R.string.ch_screening), NotificationManager.IMPORTANCE_HIGH).apply {
                setSound(null, null)
            },
        ))
    }

    // POST_NOTIFICATIONS exists from Android 13: before it, notifications need no permission
    private fun can(context: Context) = android.os.Build.VERSION.SDK_INT < 33 ||
        context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun screen(context: Context): PendingIntent = PendingIntent.getActivity(
        context, 1, Intent(context, InCallActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun action(context: Context, what: String, id: String, req: Int): PendingIntent = PendingIntent.getBroadcast(
        context, req, Intent(context, CallActionReceiver::class.java).setAction(what).putExtra(CallActionReceiver.EXTRA_ID, id),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    /** The notification follows the call on screen; none when there is no call. */
    @SuppressLint("MissingPermission") // can()
    fun update(context: Context, calls: List<CallUi>) {
        val nm = NotificationManagerCompat.from(context)
        val p = CallModel.primary(calls)
        if (p == null || !can(context)) { nm.cancel(ID_CALL); return }
        val person = Person.Builder().setName(p.title).setImportant(true).build()
        val b = if (p.state == CallState.RINGING && p.incoming) {
            NotificationCompat.Builder(context, CH_INCOMING)
                .setStyle(NotificationCompat.CallStyle.forIncomingCall(person,
                    action(context, CallActionReceiver.REJECT, p.id, 11), action(context, CallActionReceiver.ANSWER, p.id, 12)))
                .setFullScreenIntent(screen(context), true)
                .setPriority(NotificationCompat.PRIORITY_MAX)
        } else {
            NotificationCompat.Builder(context, CH_ONGOING)
                .setContentTitle(p.title)
                .setContentText(context.getString(if (p.state == CallState.HOLDING) R.string.phase_hold else R.string.notif_ongoing))
                .setUsesChronometer(p.connectedAtMillis > 0).setWhen(p.connectedAtMillis.takeIf { it > 0 } ?: System.currentTimeMillis())
                .addAction(0, context.getString(R.string.ctl_end), action(context, CallActionReceiver.END, p.id, 13))
        }
        nm.notify(ID_CALL, b.setSmallIcon(R.drawable.ic_stat_call).setCategory(NotificationCompat.CATEGORY_CALL)
            .setOngoing(true).setContentIntent(screen(context)).setVisibility(NotificationCompat.VISIBILITY_PUBLIC).build())
    }

    fun cancelCall(context: Context) = NotificationManagerCompat.from(context).cancel(ID_CALL)

    @SuppressLint("MissingPermission")
    fun missed(context: Context, count: Int, number: String?) {
        if (!can(context)) return
        val nm = NotificationManagerCompat.from(context)
        if (count <= 0) { nm.cancel(ID_MISSED); return }
        val open = PendingIntent.getActivity(context, 2,
            Intent(context, MainActivity::class.java).setAction(MainActivity.ACTION_RECENTS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        nm.notify(ID_MISSED, NotificationCompat.Builder(context, CH_MISSED)
            .setSmallIcon(R.drawable.ic_stat_call)
            .setContentTitle(context.resources.getQuantityString(R.plurals.notif_missed, count, count))
            .setContentText(number.orEmpty())
            .setCategory(NotificationCompat.CATEGORY_MISSED_CALL)
            .setContentIntent(open).setAutoCancel(true).build())
    }

    /** The screening's verdict on an unknown incoming number (hybrid mode, §189.12). */
    @SuppressLint("MissingPermission")
    fun screening(context: Context, title: String, text: String) {
        if (!can(context)) return
        NotificationManagerCompat.from(context).notify(ID_SCREENING, NotificationCompat.Builder(context, CH_SCREENING)
            .setSmallIcon(R.drawable.ic_stat_call).setContentTitle(title).setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setCategory(NotificationCompat.CATEGORY_STATUS).setTimeoutAfter(90_000).setAutoCancel(true).build())
    }
}

/** «Rispondi» / «Rifiuta» / «Termina» from a notification. Not exported. */
class CallActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(EXTRA_ID) ?: return
        when (intent.action) {
            ANSWER -> {
                CallsRegistry.answer(id)
                context.startActivity(Intent(context, InCallActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
            REJECT -> CallsRegistry.reject(id)
            END -> CallsRegistry.end(id)
        }
    }

    companion object {
        const val ANSWER = "io.github.enricof64.eri.phone.ANSWER"
        const val REJECT = "io.github.enricof64.eri.phone.REJECT"
        const val END = "io.github.enricof64.eri.phone.END"
        const val EXTRA_ID = "id"
    }
}

/**
 * Telecom asks the DEFAULT dialer to show the missed-call notification
 * (ACTION_SHOW_MISSED_CALLS_NOTIFICATION, count 0 = clear it). Only reads two extras and
 * posts a notification, so an app spoofing it can do no more than that.
 */
class MissedCallsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != TelecomManager.ACTION_SHOW_MISSED_CALLS_NOTIFICATION) return
        CallNotifications.missed(context,
            intent.getIntExtra(TelecomManager.EXTRA_NOTIFICATION_COUNT, 0),
            intent.getStringExtra(TelecomManager.EXTRA_NOTIFICATION_PHONE_NUMBER))
    }
}
