// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.location

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.CancellationSignal
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.shared.device.LocationFix
import io.github.enricof64.eri.shared.device.LocationSource
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/**
 * [LocationSource] on Android's own LocationManager (SPEC §40): the platform
 * `fused` provider (API 31), `gps`, `network`. Deliberately NOT Google Play
 * services' FusedLocationProviderClient: the phone may run without Google.
 * Used by Second Brain (Assist) and ERI Chat for `current_location`.
 *
 * One-shot reads only (`getCurrentLocation`, cancelled when the caller gives
 * up): no listener stays registered, nothing runs in the background.
 */
class AndroidLocationSource(context: Context) : LocationSource {
    private val app = context.applicationContext
    private val lm: LocationManager? = app.getSystemService(LocationManager::class.java)

    private fun granted(p: String) = ContextCompat.checkSelfPermission(app, p) == PackageManager.PERMISSION_GRANTED

    override fun hasFine(): Boolean = granted(Manifest.permission.ACCESS_FINE_LOCATION)

    override fun hasAny(): Boolean = hasFine() || granted(Manifest.permission.ACCESS_COARSE_LOCATION)

    override fun locationEnabled(): Boolean = lm?.isLocationEnabled == true

    override fun enabledProviders(): List<String> = try {
        lm?.getProviders(true).orEmpty()
    } catch (e: SecurityException) {
        emptyList()
    }

    @SuppressLint("MissingPermission") // checked by the reader (hasAny) before any call
    override suspend fun current(provider: String): LocationFix? {
        val manager = lm ?: return null
        return suspendCancellableCoroutine { cont ->
            val signal = CancellationSignal()
            cont.invokeOnCancellation { signal.cancel() }
            try {
                manager.getCurrentLocation(provider, signal, ContextCompat.getMainExecutor(app)) { loc ->
                    if (cont.isActive) cont.resume(loc?.toFix())
                }
            } catch (e: SecurityException) {
                if (cont.isActive) cont.resume(null)      // e.g. gps with only the approximate permission
            } catch (e: IllegalArgumentException) {
                if (cont.isActive) cont.resume(null)      // provider gone meanwhile
            }
        }
    }

    @SuppressLint("MissingPermission")
    override fun lastKnown(provider: String): LocationFix? = try {
        lm?.getLastKnownLocation(provider)?.toFix()
    } catch (e: SecurityException) {
        null
    } catch (e: IllegalArgumentException) {
        null
    }

    private fun Location.toFix() = LocationFix(
        lat = latitude, lon = longitude,
        accuracyM = if (hasAccuracy()) accuracy else null,
        timeMs = time, provider = provider ?: "",
    )
}

/**
 * «Condividi la posizione con ERI quando serve», per profile (SPEC §40).
 * Default ON: the Android permission is the first gate, this switch the
 * second. Device-local (SharedPreferences): no position is ever stored here.
 */
class LocationSharePrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("eri_location", Context.MODE_PRIVATE)

    fun enabled(profileId: String?): Boolean = prefs.getBoolean(key(profileId), true)

    fun setEnabled(profileId: String?, on: Boolean) {
        prefs.edit().putBoolean(key(profileId), on).apply()
    }

    private fun key(profileId: String?) = "share_" + (profileId ?: "default").replace(Regex("[^A-Za-z0-9_-]"), "_")
}
