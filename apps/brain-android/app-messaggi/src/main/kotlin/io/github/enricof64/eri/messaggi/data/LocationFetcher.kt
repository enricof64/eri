// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Looper
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Plain [LocationManager] (P1 point 6 — "manda la posizione attuale") — no Google Play services
 * `FusedLocationProviderClient`, consistent with the rest of this app family's "niente GMS"
 * policy (see CLAUDE.md: osmdroid instead of Google Maps, UnifiedPush instead of Firebase). A
 * recent-enough last-known fix is preferred (instant, no GPS warm-up); only when nothing recent
 * exists does this request one fresh single update, with a short timeout — the task explicitly
 * allows "anche solo l'ultima posizione nota se è recente", not a high-precision fix.
 *
 * Every platform call is guarded by an explicit [hasPermission] check, even though the caller
 * ([io.github.enricof64.eri.messaggi.ui.ConversationScreen]) only invokes this after the runtime
 * permission prompt already resolved — Android Lint's `MissingPermission` check looks for the
 * guard in the same call chain as the API call, not just "somewhere in the app", so this is not
 * defensive duplication, it is what makes the build's lint step pass at all.
 */
class LocationFetcher(private val context: Context) {

    fun hasPermission(): Boolean =
        context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
            context.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

    /** `null` for: no permission, no location provider enabled on the device, or a fresh-fix
     * request that timed out (`FRESH_FIX_TIMEOUT_MILLIS`) — the caller shows an error, never a
     * crash. */
    suspend fun currentLocation(): Location? {
        if (!hasPermission()) return null
        val manager = context.getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return null
        recentLastKnown(manager)?.let { return it }
        return freshFix(manager)
    }

    @SuppressLint("MissingPermission") // hasPermission() is checked right above, every call site.
    private fun recentLastKnown(manager: LocationManager): Location? {
        if (!hasPermission()) return null
        val now = System.currentTimeMillis()
        return runCatching {
            manager.allProviders
                .mapNotNull { runCatching { manager.getLastKnownLocation(it) }.getOrNull() }
                .filter { now - it.time < MAX_LAST_KNOWN_AGE_MILLIS }
                .maxByOrNull { it.time }
        }.getOrNull()
    }

    @SuppressLint("MissingPermission")
    private suspend fun freshFix(manager: LocationManager): Location? {
        if (!hasPermission()) return null
        val provider = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)
            .firstOrNull { runCatching { manager.isProviderEnabled(it) }.getOrDefault(false) }
            ?: return null
        return withTimeoutOrNull(FRESH_FIX_TIMEOUT_MILLIS) {
            suspendCancellableCoroutine { cont ->
                val listener = object : LocationListener {
                    override fun onLocationChanged(location: Location) {
                        manager.removeUpdates(this)
                        if (cont.isActive) cont.resume(location)
                    }
                }
                cont.invokeOnCancellation { runCatching { manager.removeUpdates(listener) } }
                // A fixed Looper (not whatever thread happens to call this): `currentLocation` is
                // itself a suspend function that can resume on a background dispatcher, and
                // `requestLocationUpdates` requires a Looper that is actually running.
                manager.requestLocationUpdates(provider, 0L, 0f, listener, Looper.getMainLooper())
            }
        }
    }

    private companion object {
        const val MAX_LAST_KNOWN_AGE_MILLIS = 5 * 60 * 1000L
        const val FRESH_FIX_TIMEOUT_MILLIS = 10_000L
    }
}
