// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.places

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.math.PI
import kotlin.math.asin
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * «Luoghi e tempi» on the phone (SPEC brain-assist §176.2): the places the
 * server asks the phone to watch, and the pure engine that turns location
 * fixes into enter / exit. Only the transition (place id + enter|exit) leaves
 * the phone; fixes and per-place state stay here.
 */
@Serializable
data class Geofence(
    val id: String,
    val name: String = "",
    val kind: String = "other",
    val lat: Double,
    val lon: Double,
    @SerialName("radius_m") val radiusM: Int = 120,
)

/** `GET /v1/proactive/geofences`. */
@Serializable
data class GeofenceList(
    val active: Boolean = false,
    val version: String = "",
    val fences: List<Geofence> = emptyList(),
    @SerialName("sync_s") val syncS: Long = 6 * 3600,
)

/** `POST /v1/proactive/geofence-event` answer. */
@Serializable
data class FenceEventResult(
    val handled: String? = null,
    val reason: String? = null,
    val version: String = "",
)

/** A place's state on the phone: inside or not, and since when a candidate enter waits for its dwell. */
@Serializable
data class FenceState(val inside: Boolean, val pendingSinceMs: Long? = null)

data class Fix(val lat: Double, val lon: Double, val accuracyM: Float?, val timeMs: Long)

data class Transition(val fenceId: String, val enter: Boolean)

data class Evaluation(val state: Map<String, FenceState>, val transitions: List<Transition>)

/**
 * Enter / exit with hysteresis and a dwell for shops (driving past one is not
 * entering it). A place seen for the first time takes the state of the first
 * fix WITHOUT a transition: registering the places never fires a burst.
 */
object GeofenceEngine {
    /** A fix less precise than this says nothing about small places. */
    const val MAX_ACCURACY_M = 250f
    /** Extra distance beyond the radius before an exit counts (GPS jitter at the edge). */
    const val EXIT_MARGIN_M = 60.0
    const val SHOP_DWELL_MS = 60_000L

    fun distanceM(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val r = 6_371_000.0
        val p1 = lat1 * PI / 180
        val p2 = lat2 * PI / 180
        val dp = p2 - p1
        val dl = (lon2 - lon1) * PI / 180
        val h = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2)
        return 2 * r * asin(min(1.0, sqrt(h)))
    }

    fun dwellMs(kind: String): Long = if (kind == "shop") SHOP_DWELL_MS else 0L

    fun evaluate(fences: List<Geofence>, state: Map<String, FenceState>, fix: Fix): Evaluation {
        val acc = (fix.accuracyM ?: 50f).toDouble()
        if (acc > MAX_ACCURACY_M) return Evaluation(state.filterKeys { k -> fences.any { it.id == k } }, emptyList())
        val out = mutableMapOf<String, FenceState>()
        val transitions = mutableListOf<Transition>()
        for (f in fences) {
            val d = distanceM(fix.lat, fix.lon, f.lat, f.lon)
            val inNow = d <= f.radiusM + min(acc, 50.0)
            val outNow = d > f.radiusM + maxOf(acc, EXIT_MARGIN_M)
            val prev = state[f.id]
            if (prev == null) {                       // baseline: no transition
                out[f.id] = FenceState(inside = inNow)
                continue
            }
            out[f.id] = when {
                !prev.inside && inNow -> {
                    val since = prev.pendingSinceMs ?: fix.timeMs
                    if (fix.timeMs - since >= dwellMs(f.kind)) {
                        transitions += Transition(f.id, enter = true)
                        FenceState(inside = true)
                    } else FenceState(inside = false, pendingSinceMs = since)
                }
                !prev.inside -> FenceState(inside = false)          // left before the dwell: forgotten
                outNow -> {
                    transitions += Transition(f.id, enter = false)
                    FenceState(inside = false)
                }
                else -> prev
            }
        }
        return Evaluation(out, transitions)
    }
}

/** What the phone keeps for «Luoghi e tempi» (SharedPreferences on Android, a map in the tests). */
interface PlacesStore {
    var fences: GeofenceList
    var state: Map<String, FenceState>
}

/**
 * One location fix → the transitions to send. The fences change only when the
 * server's list does ([replaceFences]): state of a place that is gone is
 * dropped, a new place starts from its baseline.
 */
class PlacesTracker(private val store: PlacesStore) {
    fun onFix(fix: Fix): List<Transition> {
        val list = store.fences
        if (!list.active || list.fences.isEmpty()) return emptyList()
        val e = GeofenceEngine.evaluate(list.fences, store.state, fix)
        store.state = e.state
        return e.transitions
    }

    fun replaceFences(next: GeofenceList) {
        val ids = next.fences.map { it.id }.toSet()
        store.state = store.state.filterKeys { it in ids }
        store.fences = next
    }
}
