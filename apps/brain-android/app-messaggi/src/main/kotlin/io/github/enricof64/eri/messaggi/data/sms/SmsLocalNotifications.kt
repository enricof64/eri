// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.core.designsystem.R as DS
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.messaggi.MainActivity
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifyLedger
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifyPolicy
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifySource
import io.github.enricof64.eri.messaggi.domain.sms.localRoomId
import io.github.enricof64.eri.messaggi.messaggiContainer
import io.github.enricof64.eri.messaggi.push.MessaggiNotificationChannel
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Opt-in notifications for SMS read from this phone, for the days the app is the only thing looking
 * (Google Messages, as the default SMS app, already notifies for every SMS). Never runs unless the
 * person turned on BOTH «Read SMS from this phone» and its notifications; the periodic job is
 * enqueued only then and cancelled otherwise ([sync]).
 */
object SmsLocalNotifications {
    private const val WORK_NAME = "messaggi-sms-local-notify"
    private const val TAG = "sms-local"

    /** (Re)aligns the background job with the switches. Cheap; call on app start/foreground and after a toggle. */
    fun sync(context: Context) {
        val app = context.applicationContext
        val c = app.messaggiContainer
        val wanted = c.localSmsSettings.enabled && c.localSmsSettings.notifyEnabled &&
            app.checkSelfPermission(Manifest.permission.READ_SMS) == PackageManager.PERMISSION_GRANTED
        val wm = WorkManager.getInstance(app)
        if (!wanted) {
            wm.cancelUniqueWork(WORK_NAME)
            return
        }
        // 30 minutes, battery not low: a looser, cheaper cadence than a foreground service and never a wake-up lock.
        val request = PeriodicWorkRequestBuilder<SmsNotifyWorker>(30, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiresBatteryNotLow(true).build())
            .build()
        wm.enqueueUniquePeriodicWork(WORK_NAME, ExistingPeriodicWorkPolicy.KEEP, request)
    }

    /** One pass: notify (once per conversation) for unread phone SMS nobody notified yet. */
    internal suspend fun run(context: Context) = withContext(Dispatchers.IO) {
        val c = context.messaggiContainer
        val settings = c.localSmsSettings
        if (!settings.enabled || !settings.notifyEnabled) return@withContext
        if (context.checkSelfPermission(Manifest.permission.READ_SMS) != PackageManager.PERMISSION_GRANTED) return@withContext
        if (!AppNotifications.canNotify(context)) return@withContext
        val now = System.currentTimeMillis()
        val watermark = settings.notifiedUpToMillis
        val rows = c.smsReader.readRecent(smsLimit = 150, mmsLimit = 0)
        val due = rows.filter {
            SmsNotifyPolicy.localNeedsNotification(it, now, c.contactResolver::nameFor, c.localSmsRead::readUpTo, watermark, c.smsNotifyLedger)
        }
        for ((key, list) in due.groupBy { it.key }) {
            post(context, key, list.sortedBy { it.timestampMillis }, c.contactResolver::nameFor, c.smsNotifyLedger)
        }
        // Rows still inside the grace period are looked at again next time.
        val settled = rows.filter { now - it.timestampMillis >= SmsNotifyPolicy.GRACE_MILLIS }.maxOfOrNull { it.timestampMillis }
        if (settled != null && settled > watermark) settings.notifiedUpToMillis = settled
    }

    private fun post(context: Context, key: String, rows: List<LocalSmsMessage>, nameFor: (String) -> String?, ledger: SmsNotifyLedger) {
        val title = SmsNotifyPolicy.titleFor(rows.last(), nameFor)
        val open = PendingIntent.getActivity(
            context, key.hashCode(),
            Intent(context, MainActivity::class.java).apply {
                action = Intent.ACTION_MAIN
                addCategory(Intent.CATEGORY_LAUNCHER)
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
                putExtra(LaunchTarget.EXTRA_ROOM_ID, localRoomId(key))
            },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        // The lock screen shows only «Messages» and the title: the text is private.
        val public = NotificationCompat.Builder(context, MessaggiNotificationChannel.ID).setSmallIcon(DS.drawable.ic_stat_eri_orb).setContentTitle(title).build()
        val builder = NotificationCompat.Builder(context, MessaggiNotificationChannel.ID)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setContentTitle(title)
            .setContentText(rows.last().body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(rows.takeLast(3).joinToString("\n") { it.body }))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(public)
            .setGroup("sms-local")
        AppNotifications.post(context, notificationId(key), builder, TAG)
        for (r in rows) ledger.record(SmsNotifySource.LOCAL, SmsNotifyPolicy.fingerprint(SmsNotifyPolicy.titleKey(title), r.body), r.timestampMillis)
    }

    private fun notificationId(key: String): Int = ("sms-local:$key").hashCode()

    /** Clears the local notification of a conversation that was just opened. */
    fun cancelFor(context: Context, key: String) {
        androidx.core.app.NotificationManagerCompat.from(context).cancel(notificationId(key))
    }
}

class SmsNotifyWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        runCatching { SmsLocalNotifications.run(applicationContext) }
        return Result.success()
    }
}

/**
 * The bridge's Matrix push for an SMS the phone already holds and has seen (or already notified)
 * is dropped; see [SmsNotifyPolicy]. Reads the provider on demand because a push can wake a
 * process that never ran the foreground catch-up.
 */
class SmsPushGate(
    private val settings: PrefsLocalSmsSettings,
    private val hasPermission: () -> Boolean,
    private val reader: SmsProviderReader,
    private val ledger: SmsNotifyLedger,
    private val readState: LocalSmsReadState,
    private val nameFor: (String) -> String?,
) {
    suspend fun isRedundant(title: String, body: String, timestampMillis: Long): Boolean {
        if (!settings.enabled || !hasPermission()) return false // the feature is off: the push behaves as before
        return withContext(Dispatchers.IO) {
            val local = reader.readRecent(smsLimit = 300, mmsLimit = 0)
            SmsNotifyPolicy.matrixPushIsRedundant(title, body, timestampMillis, local, nameFor, readState::readUpTo, ledger)
        }
    }

    fun recordPosted(title: String, body: String, timestampMillis: Long) {
        // Only worth remembering while the local notifier can use it.
        if (!settings.enabled || !settings.notifyEnabled) return
        ledger.record(SmsNotifySource.MATRIX, SmsNotifyPolicy.fingerprint(SmsNotifyPolicy.titleKey(title), body), timestampMillis)
    }
}
