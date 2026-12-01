// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.max
import kotlin.math.roundToLong

/**
 * The phone's position for ERI (SPEC §40): the device tool `current_location`.
 *
 * The server never offers it to the model. A server tool that needs to know
 * where the person is («che tempo fa?», «una farmacia qui vicino», «dove
 * sono?») asks for it, and the server uses the answer for that turn only.
 *
 * Rules, all here and tested without a phone ([PhoneLocationReader]):
 *  - platform location only (Android's LocationManager, see
 *    `AndroidLocationSource`), never Google Play services: the phone may not
 *    have them;
 *  - a fresh fix within [PhoneLocationReader.timeoutMs] (5 s), else the most
 *    recent last-known fix if it is younger than [PhoneLocationReader.maxLastKnownAgeMs];
 *  - permission «while using the app» only; nothing runs in the background
 *    and nothing is stored on the phone;
 *  - `coarse` (asked by the server, or the only permission granted): ~1 km.
 */
data class LocationFix(
    val lat: Double,
    val lon: Double,
    val accuracyM: Float?,
    /** Wall-clock time of the fix (epoch ms), as the platform reports it. */
    val timeMs: Long,
    val provider: String,
)

/** What the platform offers. Android: `AndroidLocationSource` (core:assist androidMain). */
interface LocationSource {
    /** Precise («fine») location granted. */
    fun hasFine(): Boolean

    /** Any location permission granted (fine or approximate). */
    fun hasAny(): Boolean

    /** Location turned on in the system settings. */
    fun locationEnabled(): Boolean

    /** The providers that are enabled now (`fused`, `gps`, `network`…). */
    fun enabledProviders(): List<String>

    /** One fresh fix from [provider]; null if none (or the provider failed). */
    suspend fun current(provider: String): LocationFix?

    /** The last fix [provider] knows, however old; null if none. */
    fun lastKnown(provider: String): LocationFix?
}

class PhoneLocationReader(
    private val source: LocationSource,
    private val nowMs: () -> Long,
    val timeoutMs: Long = 5_000,
    val maxLastKnownAgeMs: Long = 5 * 60_000,
) {
    /** A last-known fix this young is used at once, without waking the GPS. */
    val instantAgeMs: Long = 15_000

    fun permitted(): Boolean = source.hasAny()

    /** Providers to ask, best first; `gps` only with the precise permission. */
    fun providers(): List<String> {
        val enabled = source.enabledProviders().toSet()
        val order = if (source.hasFine()) listOf(FUSED, GPS, NETWORK) else listOf(FUSED, NETWORK)
        return order.filter { it in enabled }
    }

    suspend fun read(coarse: Boolean = false): DeviceToolResult {
        if (!source.hasAny()) return DeviceErrors.permissionRequired(DevicePermission.LOCATION)
        if (!source.locationEnabled()) {
            return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "la localizzazione è spenta nelle impostazioni del telefono")
        }
        val providers = providers()
        if (providers.isEmpty()) {
            return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "nessun fornitore di posizione attivo")
        }
        val approximate = coarse || !source.hasFine()
        val recent = bestLastKnown(providers)
        if (recent != null && age(recent) <= instantAgeMs) return ok(recent, approximate)
        val fresh = withTimeoutOrNull(timeoutMs) {
            var got: LocationFix? = null
            for (p in providers) {
                got = source.current(p)
                if (got != null) break
            }
            got
        }
        if (fresh != null) return ok(fresh, approximate)
        val last = bestLastKnown(providers)
        if (last != null && age(last) <= maxLastKnownAgeMs) return ok(last, approximate)
        return DeviceErrors.result(TIMEOUT, "il telefono non ha trovato la posizione in tempo")
    }

    private fun age(f: LocationFix): Long = max(0L, nowMs() - f.timeMs)

    /** The most recent last-known fix; at equal time, the most accurate. */
    private fun bestLastKnown(providers: List<String>): LocationFix? =
        providers.mapNotNull { runCatching { source.lastKnown(it) }.getOrNull() }
            .maxWithOrNull(compareBy<LocationFix> { it.timeMs }.thenByDescending { it.accuracyM ?: Float.MAX_VALUE })

    private fun ok(f: LocationFix, coarse: Boolean): DeviceToolResult =
        DeviceToolResult.ok(toJson(f, coarse, nowMs()))

    companion object {
        const val FUSED = "fused"
        const val GPS = "gps"
        const val NETWORK = "network"
        const val TIMEOUT = "timeout"
        const val COARSE_ACCURACY_M = 1000f

        /** The answer the server reads (brain-assist here.parse_fix). */
        fun toJson(f: LocationFix, coarse: Boolean, nowMs: Long): JsonObject = buildJsonObject {
            put("lat", if (coarse) round2(f.lat) else f.lat)
            put("lon", if (coarse) round2(f.lon) else f.lon)
            val acc = f.accuracyM
            if (coarse) put("accuracy_m", max(acc ?: 0f, COARSE_ACCURACY_M).toDouble())
            else if (acc != null) put("accuracy_m", acc.toDouble())
            put("time_ms", f.timeMs)
            put("age_s", max(0L, nowMs - f.timeMs) / 1000)
            put("provider", f.provider)
            put("coarse", coarse)
        }

        private fun round2(v: Double): Double = (v * 100).roundToLong() / 100.0
    }
}

/**
 * The `current_location` device tool. [enabled]: the profile's «Condividi la
 * posizione con ERI quando serve» (default on). [foreground]: the app is in
 * use (a read from the background is refused, whatever Android would allow).
 * [ensurePermission]: asks the person when the permission is missing and the
 * app can show a dialog now (ERI Chat); false = answer `permission_required`
 * and let the UI show its «Consenti» chip (the Assist).
 */
class CurrentLocationTool(
    private val reader: PhoneLocationReader,
    private val enabled: () -> Boolean,
    private val foreground: () -> Boolean = { true },
    private val ensurePermission: suspend () -> Boolean = { false },
) : DefinedTool(PhoneTools.CURRENT_LOCATION) {
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        if (!enabled()) {
            return DeviceErrors.result(DISABLED, "l'utente ha spento «Condividi la posizione con ERI» in questo profilo")
        }
        if (!foreground()) return DeviceErrors.result(BACKGROUND, "l'app non è in primo piano")
        if (!reader.permitted() && !ensurePermission()) {
            return DeviceErrors.permissionRequired(DevicePermission.LOCATION)
        }
        return reader.read(coarse = args.bool("coarse") == true)
    }

    companion object {
        const val DISABLED = "disabled"
        const val BACKGROUND = "background"
    }
}
