// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.incall

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import android.content.pm.PackageManager
import android.telecom.TelecomManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import io.github.enricof64.eri.phone.MainActivity
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.phoneContainerOrNull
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
    const val CH_VOIP = "calls_voip"
    /** §189.31: an incoming call while in car mode: on the phone only quietly (the car shows it). */
    const val CH_INCOMING_CAR = "calls_incoming_car"
    private const val ID_CALL = 4101
    private const val ID_MISSED = 4102
    private const val ID_RECORDING = 4104
    private const val ID_VOIP = 4107

    fun channels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannels(listOf(
            NotificationChannel(CH_INCOMING, context.getString(R.string.ch_incoming), NotificationManager.IMPORTANCE_HIGH).apply {
                setSound(null, null); enableVibration(false)
            },
            NotificationChannel(CH_ONGOING, context.getString(R.string.ch_ongoing), NotificationManager.IMPORTANCE_LOW),
            NotificationChannel(CH_MISSED, context.getString(R.string.ch_missed), NotificationManager.IMPORTANCE_DEFAULT),
            NotificationChannel(CH_INCOMING_CAR, context.getString(R.string.ch_incoming_car), NotificationManager.IMPORTANCE_LOW).apply {
                setSound(null, null); enableVibration(false)
            },
            // §189.27: quiet, no sound/vibration, never heads-up (IMPORTANCE_LOW)
            NotificationChannel(CH_VOIP, context.getString(R.string.ch_voip), NotificationManager.IMPORTANCE_LOW).apply {
                setSound(null, null); enableVibration(false)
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

    /** «Rispondi» opens the screen directly (an activity PendingIntent: no notification trampoline). */
    private fun answer(context: Context, id: String): PendingIntent = PendingIntent.getActivity(
        context, 14, Intent(context, InCallActivity::class.java).setAction(InCallActivity.ACTION_ANSWER).putExtra(CallActionReceiver.EXTRA_ID, id)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun action(context: Context, what: String, id: String, req: Int): PendingIntent = PendingIntent.getBroadcast(
        context, req, Intent(context, CallActionReceiver::class.java).setAction(what).putExtra(CallActionReceiver.EXTRA_ID, id),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    /** The notification follows the call on screen; none when there is no call. */
    @SuppressLint("MissingPermission") // can()
    fun update(context: Context, calls: List<CallUi>, recording: Boolean = false) {
        val nm = NotificationManagerCompat.from(context)
        val n = if (can(context)) build(context, calls, recording) else null
        if (n == null) nm.cancel(ID_CALL) else nm.notify(ID_CALL, n)
    }

    const val ID_CALL_PUBLIC = ID_CALL

    /** Is the call on screen ringing (an incoming alert, not an ongoing call)? */
    fun alerting(calls: List<CallUi>): Boolean = CallModel.primary(calls)?.let { it.state == CallState.RINGING && it.incoming } == true

    /**
     * The call notification for [calls], null = none. Incoming: CallStyle.forIncomingCall with
     * the full-screen intent; ongoing: CallStyle.forOngoingCall (the InCallService runs it as a
     * phoneCall foreground service, which CallStyle requires — G5).
     */
    fun build(context: Context, calls: List<CallUi>, recording: Boolean = false,
              car: Boolean = io.github.enricof64.eri.phone.data.CarMode.active(context)): android.app.Notification? {
        val p = CallModel.primary(calls) ?: return null
        val person = Person.Builder().setName(p.title).setImportant(true).build()
        val b = if (p.state == CallState.RINGING && p.incoming && car) {
            // §189.31: the car shows the call; the phone gets no full-screen activity and no heads-up
            NotificationCompat.Builder(context, CH_INCOMING_CAR)
                .setStyle(NotificationCompat.CallStyle.forIncomingCall(person,
                    action(context, CallActionReceiver.REJECT, p.id, 11), answer(context, p.id)))
                .setPriority(NotificationCompat.PRIORITY_LOW).setSilent(true)
        } else if (p.state == CallState.RINGING && p.incoming) {
            NotificationCompat.Builder(context, CH_INCOMING)
                .setStyle(NotificationCompat.CallStyle.forIncomingCall(person,
                    action(context, CallActionReceiver.REJECT, p.id, 11), answer(context, p.id)))
                .setFullScreenIntent(screen(context), true)
                .setPriority(NotificationCompat.PRIORITY_MAX)
        } else {
            NotificationCompat.Builder(context, CH_ONGOING)
                .setStyle(NotificationCompat.CallStyle.forOngoingCall(person, action(context, CallActionReceiver.END, p.id, 13)))
                .setContentText(context.getString(when {
                    recording -> R.string.notif_recording
                    p.state == CallState.HOLDING -> R.string.phase_hold
                    else -> R.string.notif_ongoing
                }))
                .setUsesChronometer(p.connectedAtMillis > 0).setWhen(p.connectedAtMillis.takeIf { it > 0 } ?: System.currentTimeMillis())
        }
        return b.setSmallIcon(R.drawable.ic_stat_call).setCategory(NotificationCompat.CATEGORY_CALL)
            .setOngoing(true).setContentIntent(screen(context)).setVisibility(NotificationCompat.VISIBILITY_PUBLIC).build()
    }

    /** Automatic recording could not start (Shizuku off, refused…): said once per call. */
    @SuppressLint("MissingPermission")
    fun recordingFailed(context: Context, reason: String) {
        if (!can(context)) return
        NotificationManagerCompat.from(context).notify(ID_RECORDING, NotificationCompat.Builder(context, CH_ONGOING)
            .setSmallIcon(R.drawable.ic_stat_call).setContentTitle(context.getString(R.string.autorec_failed))
            .setContentText(reason).setStyle(NotificationCompat.BigTextStyle().bigText(reason))
            // §189.25: one tap to Shizuku («avvia con il debug wireless»)
            .apply {
                context.packageManager.getLaunchIntentForPackage(io.github.enricof64.eri.phone.recording.ShizukuApp.PACKAGE)?.let {
                    setContentIntent(PendingIntent.getActivity(context, 5, it, PendingIntent.FLAG_IMMUTABLE))
                }
            }
            .setTimeoutAfter(10 * 60_000L).setAutoCancel(true).build())
    }

    fun cancelCall(context: Context) = NotificationManagerCompat.from(context).cancel(ID_CALL)

    /** The missed-calls notification is on screen (so Telecom's own broadcast already reached us). */
    fun missedShowing(context: Context): Boolean = runCatching {
        context.getSystemService(NotificationManager::class.java)?.activeNotifications?.any { it.id == ID_MISSED } == true
    }.getOrDefault(false)

    /** The person saw the missed calls (Recenti opened, called back): the notification goes. */
    fun cancelMissed(context: Context) { runCatching { NotificationManagerCompat.from(context).cancel(ID_MISSED) } }

    @SuppressLint("MissingPermission")
    fun missed(context: Context, count: Int, number: String?, name: String? = null,
               clear: PendingIntent? = null, callBack: PendingIntent? = null) {
        if (!can(context)) { Log.w("EriPhone", "missed-call notification not posted: notifications are off"); return }
        val nm = NotificationManagerCompat.from(context)
        if (count <= 0) { nm.cancel(ID_MISSED); return }
        // tap → Recenti already on the «Perse» filter
        val open = PendingIntent.getActivity(context, 2,
            Intent(context, MainActivity::class.java).setAction(MainActivity.ACTION_RECENTS).putExtra(MainActivity.EXTRA_MISSED_ONLY, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(context, CH_MISSED)
            .setSmallIcon(R.drawable.ic_stat_call)
            .setContentTitle(context.resources.getQuantityString(R.plurals.notif_missed, count, count))
            .setContentText(listOfNotNull(name?.takeIf { it.isNotBlank() }, number).joinToString(" · "))
            .setCategory(NotificationCompat.CATEGORY_MISSED_CALL)
            .setContentIntent(open).setAutoCancel(true)
            // the lock screen says how many, not who
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(NotificationCompat.Builder(context, CH_MISSED).setSmallIcon(R.drawable.ic_stat_call)
                .setContentTitle(context.resources.getQuantityString(R.plurals.notif_missed, count, count)).build())
            // G3: dismissing it tells Telecom the missed calls were seen
            .apply { clear?.let { setDeleteIntent(it) } }
        // «Richiama» / «Messaggio»: activity PendingIntents (Android 12+ forbids receiver trampolines)
        number?.takeIf { it.isNotBlank() }?.let { n ->
            // G3: Telecom's own call-back intent when it gives one (right SIM, right account)
            b.addAction(0, context.getString(R.string.call_back), callBack ?: PendingIntent.getActivity(context, 3,
                Intent(context, MainActivity::class.java).setAction(MainActivity.ACTION_CALL_BACK).putExtra(MainActivity.EXTRA_NUMBER, n)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            b.addAction(0, context.getString(R.string.message), PendingIntent.getActivity(context, 4,
                Intent(Intent.ACTION_SENDTO, android.net.Uri.fromParts("smsto", n, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        }
        nm.notify(ID_MISSED, b.build())
    }

        /** §189.27: the silent foreground notification of the VoIP monitor (no call in progress yet). */
        fun monitor(context: Context): android.app.Notification = NotificationCompat.Builder(context, CH_VOIP)
            .setSmallIcon(R.drawable.ic_stat_call).setContentTitle(context.getString(R.string.voip_monitor))
            .setPriority(NotificationCompat.PRIORITY_MIN).setSilent(true).setOngoing(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE).build()
    
        private fun voipAction(context: Context, what: String, pkg: String, req: Int): PendingIntent = PendingIntent.getBroadcast(
            context, req, Intent(context, CallActionReceiver::class.java).setAction(what).putExtra(CallActionReceiver.EXTRA_PACKAGE, pkg),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
    
        /** The quiet «Registra» offer for a VoIP call of [pkg] (or the Shizuku hint when it is down). */
        @SuppressLint("MissingPermission")
        fun voipOffer(context: Context, pkg: String, shizuku: Boolean, failed: Boolean) {
            if (!can(context)) return
            val name = io.github.enricof64.eri.phone.domain.VoipApps.name(pkg)
            val b = NotificationCompat.Builder(context, CH_VOIP).setSmallIcon(R.drawable.ic_stat_call)
                .setPriority(NotificationCompat.PRIORITY_LOW).setSilent(true).setOnlyAlertOnce(true).setAutoCancel(false)
                .setContentTitle(context.getString(R.string.voip_call, name))
            if (shizuku && !failed) {
                b.setContentText(context.getString(R.string.voip_offer)).addAction(0, context.getString(R.string.ctl_record), voipAction(context, CallActionReceiver.VOIP_RECORD, pkg, 20))
            } else if (failed) {
                b.setContentText(context.getString(R.string.recording_failed_start))
            } else {
                b.setContentText(context.getString(R.string.voip_need_shizuku))
                context.packageManager.getLaunchIntentForPackage(io.github.enricof64.eri.phone.recording.ShizukuApp.PACKAGE)?.let {
                    b.setContentIntent(PendingIntent.getActivity(context, 21, it, PendingIntent.FLAG_IMMUTABLE))
                }
            }
            NotificationManagerCompat.from(context).notify(ID_VOIP, b.build())
        }
    
        /** The ongoing «● Registrazione in corso — Ferma» for a VoIP call. */
        @SuppressLint("MissingPermission")
        fun voipRecording(context: Context, pkg: String) {
            if (!can(context)) return
            val name = io.github.enricof64.eri.phone.domain.VoipApps.name(pkg)
            NotificationManagerCompat.from(context).notify(ID_VOIP, NotificationCompat.Builder(context, CH_VOIP)
                .setSmallIcon(R.drawable.ic_stat_call).setPriority(NotificationCompat.PRIORITY_LOW).setSilent(true).setOngoing(true)
                .setContentTitle(context.getString(R.string.voip_call, name)).setContentText(context.getString(R.string.notif_recording))
                .addAction(0, context.getString(R.string.ctl_record_stop), voipAction(context, CallActionReceiver.VOIP_STOP, pkg, 22)).build())
        }
    
        fun cancelVoip(context: Context) = NotificationManagerCompat.from(context).cancel(ID_VOIP)
}


/** «Rispondi» / «Rifiuta» / «Termina» from a notification. Not exported. */
class CallActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(EXTRA_ID)
        when (intent.action) {
            REJECT -> CallsRegistry.reject(id ?: return)
            END -> CallsRegistry.end(id ?: return)
            VOIP_RECORD -> {
                val pkg = intent.getStringExtra(EXTRA_PACKAGE) ?: return
                context.phoneContainerOrNull?.recorder?.startVoip(pkg) { mode ->
                    if (mode == io.github.enricof64.eri.phone.domain.CaptureMode.FAILED) CallNotifications.voipOffer(context, pkg, shizuku = true, failed = true)
                    else CallNotifications.voipRecording(context, pkg)
                }
            }
            VOIP_STOP -> { context.phoneContainerOrNull?.recorder?.stop(); CallNotifications.cancelVoip(context) }
        }
    }

    companion object {
        const val REJECT = "io.github.enricof64.eri.phone.REJECT"
        const val END = "io.github.enricof64.eri.phone.END"
        const val VOIP_RECORD = "io.github.enricof64.eri.phone.VOIP_RECORD"
        const val VOIP_STOP = "io.github.enricof64.eri.phone.VOIP_STOP"
        const val EXTRA_ID = "id"
        const val EXTRA_PACKAGE = "pkg"
    }
}

/**
 * Telecom asks the DEFAULT dialer to show the missed-call notification
 * (ACTION_SHOW_MISSED_CALLS_NOTIFICATION, count 0 = clear it). The receiver is exported for Telecom
 * but the manifest requires MODIFY_PHONE_STATE of the sender, which only the system holds. Should
 * that ever be bypassed, it is still ignored unless we hold the dialer role, and only
 * system-created PendingIntents are fired (see [MissedCallsPolicy]).
 */
class MissedCallsReceiver : BroadcastReceiver() {
    @Suppress("DEPRECATION")
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != TelecomManager.ACTION_SHOW_MISSED_CALLS_NOTIFICATION) return
        // defence in depth (the manifest already limits who can send this): only act while we are the default dialer
        if (!io.github.enricof64.eri.phone.domain.MissedCallsPolicy.shouldShow(io.github.enricof64.eri.phone.data.RoleGate.isDefault(context))) return
        val count = intent.getIntExtra(TelecomManager.EXTRA_NOTIFICATION_COUNT, 0)
        val number = intent.getStringExtra(TelecomManager.EXTRA_NOTIFICATION_PHONE_NUMBER)
        // never fire a PendingIntent an arbitrary app packed in the extras: only system-created ones
        fun trusted(pi: PendingIntent?): PendingIntent? = pi?.takeIf { p ->
            io.github.enricof64.eri.phone.domain.MissedCallsPolicy.trustPendingIntent(runCatching {
                context.packageManager.getApplicationInfo(p.creatorPackage ?: "", 0).flags and android.content.pm.ApplicationInfo.FLAG_SYSTEM != 0
            }.getOrDefault(false))
        }
        val clear = trusted(intent.getParcelableExtra("android.telecom.extra.CLEAR_MISSED_CALLS_INTENT")) // TelecomManager names (system API constants)
        val callBack = trusted(intent.getParcelableExtra("android.telecom.extra.CALL_BACK_INTENT"))
        // G3: the name from the call log (a query: off the main thread, goAsync)
        val pending = goAsync()
        kotlin.concurrent.thread(name = "eri-missed") {
            try {
                val name = if (count == 1) lastMissedName(context) else null
                CallNotifications.missed(context, count, number, name, clear, callBack)
            } finally { pending.finish() }
        }
    }

    internal fun lastMissedName(context: Context): String? = runCatching {
        context.contentResolver.query(android.provider.CallLog.Calls.CONTENT_URI, arrayOf(android.provider.CallLog.Calls.CACHED_NAME),
            "${android.provider.CallLog.Calls.TYPE} = ? AND ${android.provider.CallLog.Calls.NEW} = 1",
            arrayOf(android.provider.CallLog.Calls.MISSED_TYPE.toString()), "${android.provider.CallLog.Calls.DATE} DESC")
            ?.use { if (it.moveToFirst()) it.getString(0) else null }
    }.getOrNull()
}
