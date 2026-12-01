// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.places

/**
 * Which location listeners «Luoghi e tempi» keeps (SPEC brain-assist §176.2).
 * Pure, so the battery policy is tested without a phone.
 *
 * - `passive`: the fixes other apps already ask for (maps, weather): zero
 *   extra power, the main source;
 * - one LOW-POWER request on the platform `fused` provider (AOSP, not Google
 *   Play services), else `network`: at most every [INTERVAL_MS], only after
 *   [MIN_DISTANCE_M] of movement — so a phone lying on a desk asks nothing.
 *
 * No GPS request, no foreground service, no Google services.
 */
object PlacesRegistrar {
    const val INTERVAL_MS = 10 * 60_000L
    const val MIN_INTERVAL_MS = 2 * 60_000L
    const val MIN_DISTANCE_M = 100f
    const val PASSIVE_MIN_MS = 60_000L

    data class Request(val provider: String, val intervalMs: Long, val minDistanceM: Float, val lowPower: Boolean)

    /** What should be registered now; empty = nothing (and whatever is registered is removed). */
    fun plan(
        enabled: Boolean, serverActive: Boolean, fenceCount: Int,
        hasFine: Boolean, hasBackground: Boolean, providers: List<String>,
    ): List<Request> {
        if (!enabled || !serverActive || fenceCount == 0 || !hasFine || !hasBackground) return emptyList()
        val out = mutableListOf<Request>()
        if ("passive" in providers) out += Request("passive", PASSIVE_MIN_MS, 0f, lowPower = true)
        val active = listOf("fused", "network").firstOrNull { it in providers }
        if (active != null) out += Request(active, INTERVAL_MS, MIN_DISTANCE_M, lowPower = true)
        return out
    }
}

/** The platform side of [PlacesRegistrar.plan] (LocationManager on the phone, a fake in tests). */
interface LocationUpdates {
    fun providers(): List<String>
    fun request(r: PlacesRegistrar.Request)
    fun removeAll()
}

/** Applies a plan: everything removed first, then the planned requests (idempotent). */
fun LocationUpdates.apply(plan: List<PlacesRegistrar.Request>) {
    removeAll()
    plan.forEach { request(it) }
}
