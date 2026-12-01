// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.places

import android.Manifest
import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.location.LocationRequest
import android.util.Log
import androidx.core.content.ContextCompat
import androidx.core.content.IntentCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.places.Fix
import io.github.enricof64.eri.shared.places.PlacesApi
import io.github.enricof64.eri.shared.places.PlacesTracker
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileBinding
import java.util.concurrent.TimeUnit

/**
 * «Luoghi e tempi» on the phone (SPEC brain-assist §176.2): the bound
 * profile, the list sync, the listeners, and the delivery of a transition.
 */
object PlacesCore {
    const val TAG = "BrainPlaces"
    private const val SYNC = "places-sync"
    private const val EVENTS = "places-events"

    /** Only the profile bound when the feature was turned on (as for «Chiamate»): never the active one by fallback. */
    fun profile(context: Context): Profile? {
        val id = PlacesSettings.get(context).profileId ?: return null
        return ProfileBinding.exact(context.container.profiles.state.value, id)
    }

    suspend fun api(context: Context): PlacesApi? {
        val p = profile(context) ?: return null
        val token = context.container.profiles.token(p.id) ?: return null
        return PlacesApi(p.serverUrl, token, context.container.http)
    }

    fun hasFine(context: Context) = granted(context, Manifest.permission.ACCESS_FINE_LOCATION)

    fun hasBackground(context: Context) = granted(context, Manifest.permission.ACCESS_BACKGROUND_LOCATION)

    private fun granted(context: Context, p: String) =
        ContextCompat.checkSelfPermission(context, p) == PackageManager.PERMISSION_GRANTED

    private fun network() = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** At start, after a reboot, after every settings change: listeners and the periodic sync as they should be. */
    fun ensure(context: Context) {
        val s = PlacesSettings.get(context)
        val wm = WorkManager.getInstance(context)
        if (s.enabled && s.profileId != null) {
            wm.enqueueUniquePeriodicWork(SYNC, ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<PlacesSyncWorker>(6, TimeUnit.HOURS).setConstraints(network()).build())
        } else {
            wm.cancelUniqueWork(SYNC)
        }
        register(context)
    }

    fun register(context: Context) {
        val s = PlacesSettings.get(context)
        val f = s.fences
        val updates = AndroidLocationUpdates(context)
        val plan = PlacesRegistrar.plan(s.enabled, f.active, f.fences.size, hasFine(context), hasBackground(context),
            updates.providers())
        updates.apply(plan)
        Log.i(TAG, "listeners: ${plan.map { it.provider }} for ${f.fences.size} places")
    }

    fun syncSoon(context: Context) {
        WorkManager.getInstance(context).enqueueUniqueWork("$SYNC-now", ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<PlacesSyncWorker>().setConstraints(network()).build())
    }

    /** The server's list → the tracker; listeners follow. */
    suspend fun sync(context: Context): Boolean {
        val s = PlacesSettings.get(context)
        val api = api(context) ?: return false
        return try {
            val list = api.geofences()
            if (list.version != s.fences.version || list.active != s.fences.active) PlacesTracker(s).replaceFences(list)
            s.lastSyncMs = System.currentTimeMillis()
            s.lastError = null
            register(context)
            true
        } catch (e: BrainApiException) {
            s.lastError = e.message
            Log.w(TAG, "sync failed: ${e.code}")
            false
        }
    }

    /** A fix (from the receiver): transitions queued for delivery, in order. */
    fun onFix(context: Context, loc: Location) {
        val s = PlacesSettings.get(context)
        if (!s.enabled) return
        val fix = Fix(loc.latitude, loc.longitude, if (loc.hasAccuracy()) loc.accuracy else null, loc.time)
        for (t in PlacesTracker(s).onFix(fix)) {
            WorkManager.getInstance(context).enqueueUniqueWork(EVENTS, ExistingWorkPolicy.APPEND_OR_REPLACE,
                OneTimeWorkRequestBuilder<PlacesEventWorker>()
                    .setInputData(workDataOf("fence" to t.fenceId, "enter" to t.enter))
                    .setConstraints(network()).build())
        }
    }

    /** Profile removed from the phone: off, and nothing of it kept. */
    fun forgetProfile(context: Context, profileId: String) {
        val s = PlacesSettings.get(context)
        if (s.profileId != profileId) return
        s.enabled = false
        s.profileId = null
        s.clear()
        ensure(context)
    }
}

/** LocationManager with a PendingIntent to [PlacesLocationReceiver]: no process has to stay alive. */
class AndroidLocationUpdates(context: Context) : LocationUpdates {
    private val app = context.applicationContext
    private val lm = app.getSystemService(LocationManager::class.java)

    // One PendingIntent per provider (removed one by one); mutable because the
    // system writes the location into its extras. Explicit component: only ours.
    private fun pending(provider: String): PendingIntent = PendingIntent.getBroadcast(app, 0x91a0 + KNOWN.indexOf(provider),
        Intent(app, PlacesLocationReceiver::class.java).setAction(PlacesLocationReceiver.ACTION),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE)

    override fun providers(): List<String> = runCatching { lm?.allProviders.orEmpty() }.getOrDefault(emptyList())

    @SuppressLint("MissingPermission") // PlacesRegistrar.plan checks both location permissions first
    override fun request(r: PlacesRegistrar.Request) {
        if (r.provider !in KNOWN) return
        val req = if (r.provider == "passive") {
            LocationRequest.Builder(LocationRequest.PASSIVE_INTERVAL).setMinUpdateIntervalMillis(r.intervalMs).build()
        } else {
            LocationRequest.Builder(r.intervalMs)
                .setQuality(LocationRequest.QUALITY_LOW_POWER)
                .setMinUpdateDistanceMeters(r.minDistanceM)
                .setMinUpdateIntervalMillis(PlacesRegistrar.MIN_INTERVAL_MS)
                .build()
        }
        try {
            lm?.requestLocationUpdates(r.provider, req, pending(r.provider))
        } catch (e: SecurityException) {
            Log.w(PlacesCore.TAG, "no permission for ${r.provider}")
        } catch (e: IllegalArgumentException) {
            Log.w(PlacesCore.TAG, "provider ${r.provider} unavailable")
        }
    }

    override fun removeAll() {
        KNOWN.forEach { p -> runCatching { lm?.removeUpdates(pending(p)) } }
    }

    private companion object { val KNOWN = listOf("passive", "fused", "network") }
}

/** The fixes (passive and low-power) → the tracker. Not exported: only our own PendingIntent reaches it. */
class PlacesLocationReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val many = IntentCompat.getParcelableArrayListExtra(intent, LocationManager.KEY_LOCATIONS, Location::class.java)
        val one = IntentCompat.getParcelableExtra(intent, LocationManager.KEY_LOCATION_CHANGED, Location::class.java)
        val fixes = (many ?: arrayListOf()).ifEmpty { listOfNotNull(one) }.sortedBy { it.time }
        fixes.forEach { PlacesCore.onFix(context, it) }
    }

    companion object { const val ACTION = "io.github.enricof64.eri.places.FIX" }
}

/** After a reboot or an update the system forgets the listeners: they are registered again. */
class PlacesBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            PlacesCore.ensure(context)
        }
    }
}

class PlacesSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result =
        if (PlacesCore.sync(applicationContext) || runAttemptCount >= 3) Result.success() else Result.retry()
}

/** One transition to the server; its answer says whether the list changed (an event place appeared or went). */
class PlacesEventWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val fence = inputData.getString("fence") ?: return Result.success()
        val enter = inputData.getBoolean("enter", true)
        val api = PlacesCore.api(applicationContext) ?: return Result.success()
        return try {
            val r = api.event(fence, enter)
            val s = PlacesSettings.get(applicationContext)
            s.sentToday = s.sentToday + 1
            if (r.version.isNotBlank() && r.version != s.fences.version) PlacesCore.syncSoon(applicationContext)
            Result.success()
        } catch (e: BrainApiException) {
            // a 4xx will not get better; network/5xx: a few retries, then dropped (a late «enter» is worse than none)
            if (e.status in 400..499 || runAttemptCount >= 3) Result.success() else Result.retry()
        }
    }
}
