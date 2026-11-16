package io.github.enricof64.eri.tasks.reminders

import android.Manifest
import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.tasks.MainActivity
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.domain.Due
import io.github.enricof64.eri.tasks.tasksContainer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import java.time.LocalTime
import java.time.ZoneId

/** One alarm to set: when, for which task. */
data class Alarm(val localId: String, val atMillis: Long, val index: Int) {
    /** Stable PendingIntent request code for (task, reminder). */
    val code: Int get() = (localId.hashCode() * 31 + index)
}

/**
 * When the reminders of the open tasks ring (pure, tested in RemindersTest):
 * `at` as given; `before_min` relative to the due time (a day-only due counts
 * from [dayTime], 9:00); only the future, within [horizonDays].
 */
object ReminderPlan {
    fun alarms(tasks: List<LocalTask>, nowMillis: Long, zone: ZoneId, dayTime: LocalTime = LocalTime.of(9, 0),
               horizonDays: Long = 60): List<Alarm> {
        val end = nowMillis + horizonDays * 86_400_000L
        val out = ArrayList<Alarm>()
        for (t in tasks) {
            if (t.deleted || t.fields.done) continue
            val due = Due.parse(t.fields.due, zone)
            t.fields.reminders.forEachIndexed { i, r ->
                val at: Long? = when {
                    r.at != null -> Due.parse(r.at, zone)?.let { (it as? Due.At)?.at?.toInstant()?.toEpochMilli() }
                    r.beforeMin != null && due != null -> {
                        val base = when (due) {
                            is Due.At -> due.at
                            is Due.Day -> due.date.atTime(dayTime).atZone(zone)
                        }
                        base.minusMinutes(r.beforeMin!!.toLong()).toInstant().toEpochMilli()
                    }
                    else -> null
                }
                if (at != null && at > nowMillis && at <= end) out += Alarm(t.localId, at, i)
            }
        }
        return out.sortedBy { it.atMillis }
    }
}

/**
 * Sets the alarms with AlarmManager: exact (`setExactAndAllowWhileIdle`) when
 * the person allowed «Alarms & reminders», otherwise inexact
 * (`setAndAllowWhileIdle`, may ring some minutes late) — never a crash.
 */
object ReminderScheduler {
    const val CHANNEL = "reminders"
    private const val PREFS = "reminders"
    private const val KEY_CODES = "codes"

    fun canExact(context: Context): Boolean =
        context.getSystemService(AlarmManager::class.java)?.canScheduleExactAlarms() == true

    fun exactSettingsIntent(context: Context): Intent =
        Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Uri.parse("package:" + context.packageName))

    fun notificationsAllowed(context: Context): Boolean =
        android.os.Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    fun ensureChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, context.getString(R.string.channel_reminders),
                NotificationManager.IMPORTANCE_HIGH))
        }
    }

    private fun pending(context: Context, a: Alarm): PendingIntent =
        PendingIntent.getBroadcast(context, a.code,
            Intent(context, ReminderReceiver::class.java).setAction(ReminderReceiver.ACTION_RING)
                .putExtra(ReminderReceiver.EXTRA_LOCAL_ID, a.localId),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    /** Replaces every alarm of this app with [alarms]. */
    fun apply(context: Context, alarms: List<Alarm>) {
        val am = context.getSystemService(AlarmManager::class.java) ?: return
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val old = prefs.getStringSet(KEY_CODES, emptySet()).orEmpty()
        val new = alarms.associateBy { it.code.toString() }
        for (code in old - new.keys) {
            val pi = PendingIntent.getBroadcast(context, code.toInt(), Intent(context, ReminderReceiver::class.java)
                .setAction(ReminderReceiver.ACTION_RING), PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE)
            if (pi != null) { am.cancel(pi); pi.cancel() }
        }
        val exact = canExact(context)
        for (a in alarms) {
            val pi = pending(context, a)
            try {
                if (exact) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, a.atMillis, pi)
                else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, a.atMillis, pi)
            } catch (_: SecurityException) {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, a.atMillis, pi)
            }
        }
        prefs.edit().putStringSet(KEY_CODES, new.keys).apply()
    }
}

/** The alarm rings → a notification with «Fatto» and «Rimanda 1 h»; the buttons act on the local store. */
class ReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val localId = intent.getStringExtra(EXTRA_LOCAL_ID) ?: return
        val app = context.applicationContext
        val pending = goAsync()
        scope.launch {
            try {
                val c = app.tasksContainer
                val tasks = c.activeTasks() ?: return@launch
                when (intent.action) {
                    ACTION_RING -> {
                        val t = tasks.store.get(localId) ?: return@launch
                        if (t.deleted || t.fields.done) return@launch
                        notify(app, t)
                    }
                    ACTION_DONE -> {
                        tasks.actions.setDone(localId, true)
                        NotificationManagerCompat.from(app).cancel(localId.hashCode())
                    }
                    ACTION_SNOOZE -> {
                        NotificationManagerCompat.from(app).cancel(localId.hashCode())
                        c.snoozeAlarm(localId, System.currentTimeMillis() + 3_600_000L)
                    }
                }
            } finally {
                pending.finish()
            }
        }
    }

    private fun notify(context: Context, t: LocalTask) {
        if (!ReminderScheduler.notificationsAllowed(context)) return
        ReminderScheduler.ensureChannel(context)
        val open = PendingIntent.getActivity(context, t.localId.hashCode(),
            Intent(context, MainActivity::class.java).putExtra(MainActivity.EXTRA_TASK, t.localId)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        fun action(a: String, req: Int) = PendingIntent.getBroadcast(context, t.localId.hashCode() * 7 + req,
            Intent(context, ReminderReceiver::class.java).setAction(a).putExtra(EXTRA_LOCAL_ID, t.localId),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val due = Due.parse(t.fields.due, ZoneId.systemDefault())
        val text = when (due) {
            is Due.At -> android.text.format.DateFormat.getTimeFormat(context).format(java.util.Date(due.at.toInstant().toEpochMilli()))
            else -> t.fields.notes.lineSequence().firstOrNull().orEmpty()
        }
        val n = NotificationCompat.Builder(context, ReminderScheduler.CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(t.fields.title)
            .setContentText(text)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setContentIntent(open)
            .setAutoCancel(true)
            .addAction(0, context.getString(R.string.action_done), action(ACTION_DONE, 1))
            .addAction(0, context.getString(R.string.action_snooze_hour), action(ACTION_SNOOZE, 2))
            .build()
        try {
            NotificationManagerCompat.from(context).notify(t.localId.hashCode(), n)
        } catch (_: SecurityException) {
            // permission revoked between the check and the call
        }
    }

    companion object {
        const val ACTION_RING = "io.github.enricof64.eri.tasks.RING"
        const val ACTION_DONE = "io.github.enricof64.eri.tasks.DONE"
        const val ACTION_SNOOZE = "io.github.enricof64.eri.tasks.SNOOZE"
        const val EXTRA_LOCAL_ID = "local_id"
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

        fun ringAt(context: Context, localId: String, atMillis: Long) {
            val am = context.getSystemService(AlarmManager::class.java) ?: return
            val pi = PendingIntent.getBroadcast(context, localId.hashCode() * 13,
                Intent(context, ReminderReceiver::class.java).setAction(ACTION_RING).putExtra(EXTRA_LOCAL_ID, localId),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            try {
                if (ReminderScheduler.canExact(context)) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMillis, pi)
                else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMillis, pi)
            } catch (_: SecurityException) {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMillis, pi)
            }
        }
    }
}

/** Reboot, clock or zone change, exact-alarm permission granted: set everything again. */
class RescheduleReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action !in ACTIONS) return
        context.applicationContext.tasksContainer.rescheduleReminders()
    }

    private companion object {
        val ACTIONS = setOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_TIME_CHANGED, Intent.ACTION_TIMEZONE_CHANGED,
            AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED)
    }
}
