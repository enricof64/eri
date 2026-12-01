// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

import kotlinx.datetime.toKotlinLocalTime
import io.github.enricof64.eri.brainshell.briefing.BriefingRemote
import io.github.enricof64.eri.brainshell.briefing.BriefingRepository
import io.github.enricof64.eri.brainshell.briefing.BriefingSnapshot
import io.github.enricof64.eri.brainshell.briefing.BriefingView
import io.github.enricof64.eri.brainshell.briefing.WidgetViewStore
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
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.net.AgendaApi
import kotlinx.coroutines.CancellationException
import java.time.LocalTime
import java.util.concurrent.TimeUnit

/**
 * The widget's Briefing from the ACTIVE profile (like the news): its own
 * person token, `GET /v1/agenda/widget`. The phone's push id goes along, so
 * the server can send the data-only «today changed» push (SPEC §177).
 */
class ApiBriefingRemote(private val context: Context, private val app: AppContainer) : BriefingRemote {
    override fun profileId(): String? = app.profiles.state.value.active?.id

    override suspend fun day(): AgendaWidgetDay {
        val p = app.profiles.state.value.active ?: error("no profile")
        val token = app.profiles.token(p.id) ?: error("no token")
        return AgendaApi(p.serverUrl, token, app.http).widget(PushManager.deviceId(context))
    }
}

fun briefingRepository(context: Context): BriefingRepository =
    BriefingRepository(ApiBriefingRemote(context.applicationContext, context.container), PrefsNewsKv(context))

fun widgetViews(context: Context): WidgetViewStore = WidgetViewStore(PrefsNewsKv(context))

/**
 * When the Briefing is fetched: every 15 minutes (WorkManager's floor, a
 * no-op at night), when the app opens (at most every 5 minutes), and at once
 * on the server's «today changed» push. The widget is redrawn only when what
 * it shows changed ([BriefingRepository.needsRedraw]).
 */
object BriefingWork {
    private const val TAG = "BriefingWork"
    private const val PERIODIC = "briefing-refresh"
    private const val ONCE = "briefing-refresh-now"
    private const val OPEN_GAP_MS = 5L * 60 * 1000

    private fun network() = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    fun ensure(context: Context) {
        val req = PeriodicWorkRequestBuilder<BriefingWorker>(15, TimeUnit.MINUTES)
            .setConstraints(network())
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, req)
    }

    /** A fetch now (push, refresh button), replacing a pending one. */
    fun refreshSoon(context: Context) {
        val req = OneTimeWorkRequestBuilder<BriefingWorker>()
            .setConstraints(network())
            .setInputData(androidx.work.Data.Builder().putBoolean(BriefingWorker.FORCE, true).build())
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(ONCE, ExistingWorkPolicy.REPLACE, req)
    }

    /** The app came to the foreground: refresh if the last fetch is not recent. */
    fun onAppOpen(context: Context) {
        val c = briefingRepository(context).cached()
        if (c != null && !c.failed && System.currentTimeMillis() - c.updatedAt < OPEN_GAP_MS) return
        refreshSoon(context)
    }

    suspend fun refreshNow(context: Context, force: Boolean): BriefingSnapshot {
        val repo = briefingRepository(context)
        val s = repo.load(force = force)
        if (repo.needsRedraw(s)) NewsWork.redrawWidgets(context)
        return s
    }

    internal fun log(e: Exception) = Log.w(TAG, "briefing not refreshed: ${e::class.simpleName}")
}

class BriefingWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val force = inputData.getBoolean(FORCE, false)
        if (!force && BriefingView.quietHours(LocalTime.now().toKotlinLocalTime())) return Result.success()
        return try {
            BriefingWork.refreshNow(applicationContext, force = true)
            Result.success()
        } catch (e: Exception) {
            if (e is CancellationException) throw e
            BriefingWork.log(e)
            Result.success() // the next period retries
        }
    }

    companion object {
        const val FORCE = "force"
    }
}
