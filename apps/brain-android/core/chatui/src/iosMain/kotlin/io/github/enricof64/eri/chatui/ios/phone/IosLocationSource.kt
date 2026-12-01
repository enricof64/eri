// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.ios.phone

import io.github.enricof64.eri.shared.device.LocationFix
import io.github.enricof64.eri.shared.device.LocationSource
import io.github.enricof64.eri.shared.device.PhoneLocationReader
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.useContents
import kotlinx.coroutines.suspendCancellableCoroutine
import platform.CoreLocation.CLAuthorizationStatus
import platform.CoreLocation.CLLocation
import platform.CoreLocation.CLLocationManager
import platform.CoreLocation.CLLocationManagerDelegateProtocol
import platform.CoreLocation.kCLAuthorizationStatusAuthorizedAlways
import platform.CoreLocation.kCLAuthorizationStatusAuthorizedWhenInUse
import platform.CoreLocation.kCLAuthorizationStatusDenied
import platform.CoreLocation.kCLAuthorizationStatusRestricted
import platform.CoreLocation.kCLLocationAccuracyHundredMeters
import platform.Foundation.NSError
import platform.Foundation.NSDate
import platform.Foundation.timeIntervalSince1970
import platform.darwin.NSObject
import kotlin.coroutines.resume

/** What the person has decided about location for this app (iOS never asks twice, so [DENIED] and [RESTRICTED] end the conversation). */
internal enum class LocationAccess { UNDECIDED, GRANTED, DENIED, RESTRICTED, SERVICES_OFF }

/**
 * CoreLocation for ERI's `current_location` device tool (SPEC §40, §400), «while using the app» only. The manager is created on the
 * main thread and kept here (a delegate and a manager that are collected stop calling back). iOS gives one provider, so it is
 * reported as `fused` (the reader only asks providers it knows); approximate location (iOS 14+) is reported as «not precise».
 */
@OptIn(ExperimentalForeignApi::class)
internal class IosLocationSource : LocationSource {
    private val manager = CLLocationManager().also { it.desiredAccuracy = kCLLocationAccuracyHundredMeters }
    private var authWaiter: ((LocationAccess) -> Unit)? = null
    private var fixWaiter: ((CLLocation?) -> Unit)? = null

    // CLLocationManager keeps its delegate weakly: this field is what keeps it alive
    private val delegate = LocationDelegate(
        onAuth = { val a = access(); if (a != LocationAccess.UNDECIDED) authWaiter?.invoke(a) },
        onFix = { fixWaiter?.invoke(it) },
    )

    init { manager.delegate = delegate }

    fun access(): LocationAccess {
        if (!CLLocationManager.locationServicesEnabled()) return LocationAccess.SERVICES_OFF
        return when (manager.authorizationStatus) {
            kCLAuthorizationStatusAuthorizedAlways, kCLAuthorizationStatusAuthorizedWhenInUse -> LocationAccess.GRANTED
            kCLAuthorizationStatusDenied -> LocationAccess.DENIED
            kCLAuthorizationStatusRestricted -> LocationAccess.RESTRICTED
            else -> LocationAccess.UNDECIDED
        }
    }

    /** Asks «while using the app» when nothing was decided yet and waits for the answer; returns what the person chose. */
    suspend fun ensure(): LocationAccess {
        val now = access()
        if (now != LocationAccess.UNDECIDED) return now
        return suspendCancellableCoroutine { k ->
            authWaiter = { a -> authWaiter = null; if (k.isActive) k.resume(a) }
            k.invokeOnCancellation { authWaiter = null }
            manager.requestWhenInUseAuthorization()
        }
    }

    // ── LocationSource (what PhoneLocationReader reads) ──
    override fun hasFine(): Boolean = access() == LocationAccess.GRANTED && manager.accuracyAuthorization == platform.CoreLocation.CLAccuracyAuthorization.CLAccuracyAuthorizationFullAccuracy
    override fun hasAny(): Boolean = access() == LocationAccess.GRANTED
    override fun locationEnabled(): Boolean = CLLocationManager.locationServicesEnabled()
    override fun enabledProviders(): List<String> = listOf(PhoneLocationReader.FUSED)
    override fun lastKnown(provider: String): LocationFix? = manager.location?.toFix()

    override suspend fun current(provider: String): LocationFix? = suspendCancellableCoroutine { k ->
        fixWaiter = { loc -> fixWaiter = null; if (k.isActive) k.resume(loc?.toFix()) }
        k.invokeOnCancellation { fixWaiter = null }
        manager.requestLocation()
    }

    private fun CLLocation.toFix(): LocationFix {
        val (lat, lon) = coordinate.useContents { latitude to longitude }
        return LocationFix(lat, lon, horizontalAccuracy.toFloat().takeIf { it >= 0f }, (timestamp.timeIntervalSince1970 * 1000).toLong(), PhoneLocationReader.FUSED)
    }
}

/** The CLLocationManager delegate as a named class (an anonymous or `object` NSObject subclass fails to link in Kotlin/Native). */
@OptIn(ExperimentalForeignApi::class)
internal class LocationDelegate(
    private val onAuth: () -> Unit,
    private val onFix: (CLLocation?) -> Unit,
) : NSObject(), CLLocationManagerDelegateProtocol {
    override fun locationManagerDidChangeAuthorization(manager: CLLocationManager) = onAuth()
    override fun locationManager(manager: CLLocationManager, didUpdateLocations: List<*>) = onFix(didUpdateLocations.lastOrNull() as? CLLocation)
    override fun locationManager(manager: CLLocationManager, didFailWithError: NSError) = onFix(null)
}
