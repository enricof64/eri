// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.agenda

import android.content.Context
import android.util.Log
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.shared.agenda.AgendaPlan
import io.github.enricof64.eri.shared.agenda.PhoneEventsUpload
import io.github.enricof64.eri.shared.net.BrainApiException
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.concurrent.TimeUnit

/**
 * The phone's work calendar for the morning brief (SPEC brain-assist §35.3).
 *
 * A daily WorkManager job, [AgendaPlan.LEAD_MINUTES] before the brief, on the
 * chosen days: it reads today's and tomorrow's events of the TICKED calendars
 * and posts the minimal summary to `/v1/agenda/phone-events`, with a TTL that
 * ends an hour after the brief. The server keeps it in memory and drops it
 * once the brief is composed. WorkManager timing is best effort (Doze): a run
 * that comes after the brief + 1 h sends nothing.
 */
object AgendaWork {
    private const val TAG = "AgendaWork"
    private const val PERIODIC = "agenda-phone-upload"
    private const val ONCE = "agenda-phone-upload-now"

    private fun constraints() = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** At start-up and after every settings change. */
    fun ensure(context: Context) {
        val s = AgendaSettings.get(context)
        val wm = WorkManager.getInstance(context)
        if (!s.phoneUpload || s.calendarIds.isEmpty()) {
            wm.cancelUniqueWork(PERIODIC)
            s.scheduledKey = null
            return
        }
        val key = "${s.time}|${s.days.joinToString(",")}"
        val now = ZonedDateTime.now()
        val delay = AgendaPlan.minutesUntilUpload(now.dayOfWeek.value - 1, now.hour * 60 + now.minute, s.time, s.days)
        if (delay == null) {
            wm.cancelUniqueWork(PERIODIC)
            s.scheduledKey = null
            return
        }
        // Daily at the same minute; the worker itself skips the days not chosen.
        val req = PeriodicWorkRequestBuilder<AgendaWorker>(1, TimeUnit.DAYS)
            .setInitialDelay(delay, TimeUnit.MINUTES).setConstraints(constraints()).build()
        val policy = if (s.scheduledKey == key) ExistingPeriodicWorkPolicy.KEEP else ExistingPeriodicWorkPolicy.CANCEL_AND_REENQUEUE
        wm.enqueueUniquePeriodicWork(PERIODIC, policy, req)
        s.scheduledKey = key
    }

    /** «Invia ora» from the settings (ignores the day/time window). */
    fun uploadSoon(context: Context) {
        WorkManager.getInstance(context).enqueueUniqueWork(
            ONCE, ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<AgendaWorker>().setConstraints(constraints())
                .setInputData(androidx.work.Data.Builder().putBoolean(AgendaWorker.FORCE, true).build()).build(),
        )
    }

    /** One run. Returns true if it should be retried (network). */
    suspend fun runOnce(context: Context, force: Boolean): Boolean {
        val s = AgendaSettings.get(context)
        fun done(msg: String): Boolean { s.lastUploadResult = msg; s.lastUploadAt = System.currentTimeMillis(); return false }
        if (!s.phoneUpload) return false
        if (!PhoneCalendars.canRead(context)) return done("Permesso Calendario mancante")
        if (s.calendarIds.isEmpty()) return done("Nessun calendario scelto")
        val zone = runCatching { ZoneId.systemDefault() }.getOrDefault(ZoneId.of("Europe/Paris"))
        val now = ZonedDateTime.now(zone)
        val ttl = AgendaPlan.ttlForNow(now.dayOfWeek.value - 1, now.hour * 60 + now.minute, s.time, s.days)
            ?: if (force) AgendaPlan.MIN_TTL_S * 6 else return false        // not a brief day, or too late
        val today: LocalDate = now.toLocalDate()
        val from = today.atStartOfDay(zone).toInstant().toEpochMilli()
        val to = today.plusDays(2).atStartOfDay(zone).toInstant().toEpochMilli()
        val events = AgendaPlan.select(PhoneCalendars.events(context, from, to), s.calendarIds)
        val names = PhoneCalendars.list(context).filter { it.id in s.calendarIds }.map { it.name }
        val api = AgendaSettings.api(context) ?: return done("Nessun profilo legato a ERI Agenda")
        return try {
            api.uploadPhoneEvents(PhoneEventsUpload(events, names, ttl))
            done("${events.size} eventi inviati")
        } catch (e: BrainApiException) {
            if (e.status == 0) {
                s.lastUploadResult = "Senza rete: riprovo"
                true
            } else {
                Log.w(TAG, "upload refused: ${e.code}")
                done(if (e.code == "agenda.phone_calendar_off") "Spento sul server: riaccendilo qui" else "Rifiutato dal server (${e.code})")
            }
        }
    }
}

class AgendaWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = try {
        if (AgendaWork.runOnce(applicationContext, inputData.getBoolean(FORCE, false)) && runAttemptCount < 4) Result.retry()
        else Result.success()
    } catch (e: Exception) {
        Log.w("AgendaWork", "upload failed: ${e::class.simpleName}")
        if (runAttemptCount < 3) Result.retry() else Result.failure()
    }

    companion object { const val FORCE = "force" }
}
