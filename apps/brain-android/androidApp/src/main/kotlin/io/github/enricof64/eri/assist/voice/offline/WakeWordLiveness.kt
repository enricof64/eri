// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.offline

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import androidx.annotation.StringRes
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.MainActivity
import io.github.enricof64.eri.R
import io.github.enricof64.eri.containerOrNull
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.profile.assistantName
import java.util.concurrent.TimeUnit

/**
 * Keeps an eye on «the wake word is ON but the service is not alive». A periodic worker, app
 * launch and the assistant service all call [check]; when the service cannot be restarted from
 * where we are (Android 14+ does not let a microphone service start from the background) the
 * person gets ONE notification whose action button restarts it — tapping a notification action is a
 * documented exemption. The notification goes away by itself when the service listens again.
 * The wake-word setting is never touched here.
 */
object WakeWordLiveness {
    private const val TAG = "BrainVoice"
    private const val WORK = "wake-word-liveness"
    private const val CHANNEL = "parola_attivazione_stato"
    private const val ALERT_ID = 4312

    fun ensureScheduled(context: Context) {
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            WORK, ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<WakeWordLivenessWorker>(15, TimeUnit.MINUTES).build(),
        )
    }

    /** [source] only labels the log line. [tryStart]: attempt a restart (the system may refuse; that is recorded and notified). */
    fun check(context: Context, source: String, tryStart: Boolean) {
        val app = context.applicationContext
        val c = app.containerOrNull ?: return
        WakeWordStatus.restore(app)
        val wantOn = c.offlineVoice.settings.value.wakeWord
        val status = WakeWordStatus.state.value
        val mic = ContextCompat.checkSelfPermission(app, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        val model = runCatching { c.offlineVoice.wakeWord.isAvailable() }.getOrDefault(false)
        val verdict = WakeWordHealth.verdict(wantOn, status.running, mic, model)
        Log.i(TAG, "wake word liveness [$source]: verdict=$verdict reason=${status.reason.code}")
        when (verdict) {
            WakeVerdict.OFF, WakeVerdict.HEALTHY -> cancelAlert(app)
            WakeVerdict.PREREQUISITE_MISSING -> {
                val r = if (!mic) WakeStopReason.NO_PERMISSION else WakeStopReason.MODEL_MISSING
                WakeWordStatus.setReason(app, r)
                postAlert(app, r)
            }
            WakeVerdict.DEAD -> {
                val r = WakeWordHealth.inferReason(true, false, WakeWordStatus.wasRunningPersisted(app), status.reason)
                WakeWordStatus.setReason(app, r)
                if (tryStart && WakeWordHealth.mayAutoStart(r)) {
                    // On failure start() records START_REFUSED and posts the notification itself.
                    WakeWordService.start(app)
                } else {
                    postAlert(app, r)
                }
            }
        }
    }

    @StringRes
    fun reasonText(r: WakeStopReason): Int = when (r) {
        WakeStopReason.NONE, WakeStopReason.NOT_STARTED -> R.string.wake_why_not_started
        WakeStopReason.PROCESS_KILLED -> R.string.wake_why_killed
        WakeStopReason.START_REFUSED -> R.string.wake_why_refused
        WakeStopReason.PROBE_GUARD -> R.string.wake_why_probe
        WakeStopReason.MODEL_ERROR -> R.string.wake_why_model_error
        WakeStopReason.MIC_UNAVAILABLE -> R.string.wake_why_mic
        WakeStopReason.NO_PERMISSION -> R.string.wake_why_perm
        WakeStopReason.MODEL_MISSING -> R.string.wake_why_model
    }

    fun postAlert(context: Context, reason: WakeStopReason) {
        runCatching {
            val nm = NotificationManagerCompat.from(context)
            if (!nm.areNotificationsEnabled()) return
            val sys = context.getSystemService(NotificationManager::class.java)
            if (sys.getNotificationChannel(CHANNEL) == null) {
                sys.createNotificationChannel(NotificationChannel(CHANNEL, context.getString(R.string.wake_alert_channel), NotificationManager.IMPORTANCE_DEFAULT).apply { setShowBadge(false) })
            }
            val c = context.containerOrNull
            val label = c?.offlineVoice?.wakeWordSpec()?.label ?: "ERI"
            val open = PendingIntent.getActivity(context, 2, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
            val b = NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
                .setColor(Notifier.ORB_ACCENT)
                .setContentTitle(context.getString(R.string.wake_alert_title, label))
                .setContentText(context.getString(reasonText(reason)))
                .setStyle(NotificationCompat.BigTextStyle().bigText(context.getString(reasonText(reason))))
                .setContentIntent(open).setAutoCancel(true).setOnlyAlertOnce(true)
                .setCategory(NotificationCompat.CATEGORY_STATUS)
            if (!reason.needsPrerequisite) {
                val name = c?.let { runCatching { it.profiles.assistantName() }.getOrNull() } ?: "ERI"
                val text = if (reason == WakeStopReason.PROBE_GUARD) context.getString(R.string.wake_try_again) else context.getString(R.string.wake_reactivate, name)
                // A notification action is a documented exemption for starting a microphone foreground service.
                b.addAction(0, text, WakeWordService.reactivateIntent(context))
            }
            @Suppress("MissingPermission") // areNotificationsEnabled() checked above
            nm.notify(ALERT_ID, b.build())
        }.onFailure { Log.w(TAG, "wake word alert not posted: ${it.javaClass.simpleName}") }
    }

    fun cancelAlert(context: Context) {
        runCatching { NotificationManagerCompat.from(context).cancel(ALERT_ID) }
    }

    fun isIgnoringBatteryOptimizations(context: Context): Boolean =
        context.getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(context.packageName) == true

    /** User-initiated only: the system's own «allow this app to run in the background» dialog. */
    fun batteryOptimizationIntent(context: Context): Intent =
        Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}"))
}

class WakeWordLivenessWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        runCatching { WakeWordLiveness.check(applicationContext, "worker", tryStart = true) }
            .onFailure { Log.w("BrainVoice", "wake word liveness check failed: ${it.javaClass.simpleName}") }
        return Result.success()
    }
}
