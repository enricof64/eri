// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.places

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** A place of «Luoghi e tempi» (`places` of `/v1/proactive/context`). */
@Serializable
data class ContextPlace(
    val id: String = "",
    val name: String = "",
    val kind: String = "other",
    val address: String = "",
    val lat: Double? = null,
    val lon: Double? = null,
    @SerialName("radius_m") val radiusM: Int? = null,
)

@Serializable
data class ContextActive(val leave: Boolean = false, val places: Boolean = false)

/** `GET /v1/proactive/context` (the same settings as the web «Impostazioni → ERI proattivo»). */
@Serializable
data class ContextPrefs(
    @SerialName("leave_alerts") val leaveAlerts: Boolean = false,
    @SerialName("leave_margin_min") val leaveMarginMin: Int = 10,
    @SerialName("leave_mode") val leaveMode: String = "auto",
    @SerialName("place_triggers") val placeTriggers: Boolean = false,
    @SerialName("shop_reminders") val shopReminders: Boolean = true,
    @SerialName("home_summary") val homeSummary: Boolean = true,
    @SerialName("announce_return") val announceReturn: Boolean = false,
    @SerialName("llm_phrasing") val llmPhrasing: Boolean = false,
    val places: List<ContextPlace> = emptyList(),
    val active: ContextActive = ContextActive(),
    @SerialName("home_configured") val homeConfigured: Boolean = false,
    @SerialName("router_configured") val routerConfigured: Boolean = false,
)

/**
 * Client of «Luoghi e tempi» (`/v1/proactive/context|geofences|geofence-event`,
 * SPEC brain-assist §176) for ONE profile.
 */
class PlacesApi(serverUrl: String, private val token: String, private val http: HttpClient) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun context(): ContextPrefs = decode(call { http.get("$baseUrl/v1/proactive/context") { bearerAuth(token) } },
        ContextPrefs.serializer())

    /** Saves only the switches and the margin (places are edited by [savePlaces]). */
    suspend fun setSwitches(fields: Map<String, Any>): ContextPrefs {
        val body = buildJsonObject {
            for ((k, v) in fields) when (v) {
                is Boolean -> put(k, v)
                is Int -> put(k, v)
                is String -> put(k, v)
            }
        }
        return putContext(body)
    }

    suspend fun savePlaces(places: List<ContextPlace>): ContextPrefs {
        val body = buildJsonObject {
            put("places", kotlinx.serialization.json.JsonArray(places.map { p ->
                buildJsonObject {
                    if (p.id.isNotBlank()) put("id", p.id)
                    put("name", p.name)
                    put("kind", p.kind)
                    put("address", p.address)
                    // unchanged address: keep the coordinates (no new geocoding)
                    if (p.lat != null && p.lon != null) { put("lat", p.lat); put("lon", p.lon) }
                    p.radiusM?.let { put("radius_m", it) }
                }
            }))
        }
        return putContext(body)
    }

    private suspend fun putContext(body: JsonObject): ContextPrefs = decode(call {
        http.put("$baseUrl/v1/proactive/context") {
            bearerAuth(token)
            contentType(ContentType.Application.Json)
            setBody(body.toString())
        }
    }, ContextPrefs.serializer())

    suspend fun geofences(): GeofenceList =
        decode(call { http.get("$baseUrl/v1/proactive/geofences") { bearerAuth(token) } }, GeofenceList.serializer())

    /** One transition: the place id and enter|exit, never a position. */
    suspend fun event(fenceId: String, enter: Boolean): FenceEventResult = decode(call {
        http.post("$baseUrl/v1/proactive/geofence-event") {
            bearerAuth(token)
            contentType(ContentType.Application.Json)
            setBody(buildJsonObject { put("fence_id", fenceId); put("transition", if (enter) "enter" else "exit") }.toString())
        }
    }, FenceEventResult.serializer())

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (!resp.status.isSuccess()) {
            val text = runCatching { resp.bodyAsText() }.getOrDefault("")
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(resp.status.value, detail?.code ?: "http_${resp.status.value}",
                detail?.message ?: text.take(200).ifBlank { resp.status.description })
        }
        return resp
    }

    private suspend fun <T> decode(resp: HttpResponse, s: kotlinx.serialization.KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(s, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}

/**
 * «Portami lì» (SPEC §176.1): `brain://navigate?lat=…&lon=…&label=…` from a
 * leave-time notification → a `geo:` link any maps app opens. Null when the
 * link is not one or its coordinates are not a place.
 */
object NavigateLink {
    data class Target(val lat: Double, val lon: Double, val label: String)

    fun parse(link: String?): Target? {
        if (link == null || !link.startsWith("brain://navigate?")) return null
        val q = link.substringAfter('?').split('&').mapNotNull {
            val i = it.indexOf('=')
            if (i <= 0) null else it.substring(0, i) to decode(it.substring(i + 1))
        }.toMap()
        val lat = q["lat"]?.toDoubleOrNull() ?: return null
        val lon = q["lon"]?.toDoubleOrNull() ?: return null
        if (!lat.isFinite() || !lon.isFinite() || lat !in -90.0..90.0 || lon !in -180.0..180.0 || (lat == 0.0 && lon == 0.0)) return null
        return Target(lat, lon, (q["label"] ?: "").take(60))
    }

    /** RFC 3986 percent-decoding (UTF-8); a malformed escape is kept as is. */
    private fun decode(s: String): String {
        val bytes = ArrayList<Byte>()
        var i = 0
        while (i < s.length) {
            val c = s[i]
            if (c == '%' && i + 2 < s.length) {
                val h = s.substring(i + 1, i + 3).toIntOrNull(16)
                if (h != null) { bytes += h.toByte(); i += 3; continue }
            }
            if (c == '+') bytes += ' '.code.toByte() else c.toString().encodeToByteArray().forEach { bytes += it }
            i++
        }
        return bytes.toByteArray().decodeToString()
    }
}
