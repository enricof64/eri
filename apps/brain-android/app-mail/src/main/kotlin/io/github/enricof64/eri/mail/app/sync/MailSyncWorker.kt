// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.sync

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.mail.app.mailContainer
import io.github.enricof64.eri.mail.app.push.MailNotifier
import io.github.enricof64.eri.mail.app.push.MailPushManager
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.statement.bodyAsText
import io.ktor.http.HttpHeaders
import io.ktor.http.isSuccess
import java.util.concurrent.TimeUnit

/**
 * The periodic check (every [MailSyncPolicy.INTERVAL_MINUTES] minutes, on a network, not on a low battery, only while the app was opened
 * in the last 7 days). It asks the server for ONE number, the unread count (`GET /v1/mail/inbox/counts`), and never reads or decrypts the
 * saved mail. A rise is announced as a count (like the push) only when the push alert is not registered, so nobody is told twice.
 */
class MailSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ctx = applicationContext
        val app = ctx.mailContainer
        val prefs = MailAlertPrefs(ctx)
        val profile = app.profiles.state.value.active
        if (MailSyncPolicy.decide(prefs.syncOn, prefs.lastOpenedMs, System.currentTimeMillis(), profile != null) == MailSyncPolicy.Decision.STOP || profile == null) {
            // not wanted (off, signed out, or the app has not been opened for a week): stop until the app is opened again
            MailSyncScheduler.cancel(ctx)
            return Result.success()
        }
        val token = app.profiles.token(profile.id) ?: return Result.success()
        val unread = try {
            val r = app.http.get(normalizeServerUrl(profile.serverUrl) + "/v1/mail/inbox/counts") { header(HttpHeaders.Authorization, "Bearer $token") }
            if (!r.status.isSuccess()) return Result.success() // a refused token or a mail module that is off: nothing to retry harder
            MailSyncPolicy.unreadOf(r.bodyAsText()) ?: return Result.success()
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: io.ktor.client.plugins.ResponseException) {
            return Result.success() // the server answered no: it will answer no again in a minute
        } catch (e: Exception) {
            return Result.retry()
        }
        MailPushManager.refresh(ctx) // this process may not have read the registration yet
        val pushRegistered = MailPushManager.state.value.let { it.enabled && it.registered }
        val n = MailSyncPolicy.toAnnounce(prefs.lastUnread, unread, pushRegistered, MailNotifier.canNotify(ctx))
        prefs.lastUnread = unread
        if (n != null) MailNotifier.show(ctx, n)
        return Result.success()
    }
}

/** Schedules the check: unique, so enqueueing again never stacks a second one. */
object MailSyncScheduler {
    private const val NAME = "mail-sync-periodic"

    fun ensure(context: Context) {
        val req = PeriodicWorkRequestBuilder<MailSyncWorker>(MailSyncPolicy.INTERVAL_MINUTES, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).setRequiresBatteryNotLow(true).build())
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.KEEP, req)
    }

    fun cancel(context: Context) {
        WorkManager.getInstance(context).cancelUniqueWork(NAME)
    }
}
