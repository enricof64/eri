// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.video

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

// Video calls over the server's LiveKit service (contract: POST/GET/DELETE /v1/calls/video, POST .../rotate).
// SECRETS: `host_url` and `guest_url` carry a token (and the E2EE key in the fragment). They are never part of a
// toString, a log line or an error message in this file.

enum class VideoRecording(val wire: String) { OFF("off"), HOST("host") }

/** `POST /v1/calls/video` body. Names are the server contract. */
@Serializable
data class VideoCallRequest(
    val title: String? = null,
    @SerialName("ttl_s") val ttlS: Long? = null,
    val e2ee: Boolean = true,
    val password: String? = null,
    val lobby: Boolean? = null,
    val recording: String = VideoRecording.OFF.wire,
    @SerialName("contact_ref") val contactRef: String? = null,
)

@Serializable
data class VideoCall(
    @SerialName("call_id") val callId: String,
    @SerialName("host_url") val hostUrl: String? = null,
    @SerialName("guest_url") val guestUrl: String? = null,
    @SerialName("expires_at") val expiresAt: JsonElement? = null,
    val features: JsonElement? = null,
) {
    /** Epoch seconds when the server sends a number, else null (an ISO string is left to the server's own page). */
    val expiresAtEpochS: Long? get() = (expiresAt as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toDoubleOrNull()?.toLong()

    /** True when the server says the host may turn E2EE off from the app (`features.e2ee_optional`). */
    val e2eeOptional: Boolean get() = (features as? JsonObject)?.get("e2ee_optional").let { (it as? JsonPrimitive)?.booleanOrNull } == true

    override fun toString(): String = "VideoCall(callId=$callId, urls=redacted)"
}

enum class VideoErrorKind { OFFLINE, DISABLED, EXPIRED, UNAUTHORIZED, INVALID, SERVER }

object VideoErrors {
    /** The one place an API failure becomes something the UI can word: 0 offline, 403/404 off, 410 gone, 401 sign in, 400/422 bad request. */
    fun kind(e: Throwable): VideoErrorKind {
        val s = (e as? BrainApiException)?.status ?: return VideoErrorKind.SERVER
        return when {
            s == 0 -> VideoErrorKind.OFFLINE
            s == 401 -> VideoErrorKind.UNAUTHORIZED
            s == 403 || s == 404 || s == 501 || s == 503 -> VideoErrorKind.DISABLED
            s == 410 -> VideoErrorKind.EXPIRED
            s == 400 || s == 409 || s == 422 -> VideoErrorKind.INVALID
            else -> VideoErrorKind.SERVER
        }
    }
}

/** REST client of the video-call contract for ONE profile. */
class VideoCallsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun create(req: VideoCallRequest): VideoCall = decode(call {
        http.post("$baseUrl/v1/calls/video") { auth(); contentType(ContentType.Application.Json); setBody(BrainJson.encodeToString(VideoCallRequest.serializer(), req)) }
    })

    suspend fun get(callId: String): VideoCall = decode(call { http.get("$baseUrl/v1/calls/video/${callId.encodeURLPathPart()}") { auth() } })

    suspend fun end(callId: String) { call { http.delete("$baseUrl/v1/calls/video/${callId.encodeURLPathPart()}") { auth() } } }

    /** A fresh guest link for the same call (the old one stops working). */
    suspend fun rotate(callId: String): VideoCall = decode(call {
        http.post("$baseUrl/v1/calls/video/${callId.encodeURLPathPart()}/rotate") { auth(); contentType(ContentType.Application.Json); setBody("{}") }
    })

    private fun HttpRequestBuilder.auth() { if (token.isNotEmpty()) bearerAuth(token) }

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) {
            throw BrainApiException(0, "network", "network error", e)   // not e.message: a URL with a token could be in it
        }
        if (!resp.status.isSuccess()) {
            val text = runCatching { resp.bodyAsText() }.getOrDefault("")
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(resp.status.value, detail?.code ?: "http_${resp.status.value}", detail?.message ?: resp.status.description)
        }
        return resp
    }

    private suspend fun decode(resp: HttpResponse): VideoCall = try {
        BrainJson.decodeFromString(VideoCall.serializer(), resp.bodyAsText())
    } catch (e: Exception) {
        throw BrainApiException(resp.status.value, "decode", "unexpected response format")
    }

    companion object {
        /** `GET /v1/capabilities` and `GET /v1/me` both go through [VideoCapability.parse]; a failure means «off». */
        suspend fun capability(serverUrl: String, token: String, http: HttpClient): VideoCapability {
            val base = normalizeServerUrl(serverUrl)
            suspend fun json(path: String): JsonElement? = try {
                val r = http.get("$base$path") { if (token.isNotEmpty()) bearerAuth(token) }
                if (r.status.isSuccess()) BrainJson.parseToJsonElement(r.bodyAsText()) else null
            } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            return VideoCapability.parse(json("/v1/capabilities"), json("/v1/me"))
        }
    }
}

/**
 * Whether the server offers video calls to this person. The location of the flag is not final on the server, so the
 * reader accepts the places a feature flag lives and defaults to OFF on anything missing, odd or failed:
 * `/v1/capabilities` `modules.video_calls` | `video_calls` | `features.video_calls` (map or list), same under `/v1/me`.
 */
data class VideoCapability(val enabled: Boolean = false, val e2eeOffAllowed: Boolean = false) {
    companion object {
        val OFF = VideoCapability()

        fun parse(vararg docs: JsonElement?): VideoCapability {
            val found = docs.mapNotNull { flag(it) }
            val on = found.any { it }
            val off = docs.any { d -> (d as? JsonObject)?.let { o -> bool(o["video_calls_e2ee_off"]) } == true }
            return VideoCapability(enabled = on, e2eeOffAllowed = on && off)
        }

        private fun bool(e: JsonElement?): Boolean? = (e as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull

        private fun flag(doc: JsonElement?): Boolean? {
            val o = doc as? JsonObject ?: return null
            bool(o["video_calls"])?.let { return it }
            bool((o["modules"] as? JsonObject)?.get("video_calls"))?.let { return it }
            return when (val f = o["features"]) {
                is JsonObject -> bool(f["video_calls"])
                is JsonArray -> f.any { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content == "video_calls" }.takeIf { it }
                else -> null
            }
        }
    }
}

/** Link lifetime presets of Settings. */
enum class VideoTtl(val seconds: Long) { HOUR(3_600), DAY(86_400), WEEK(604_800) }

/** The person's defaults. E2EE is on unless the server allows turning it off AND the person did. */
class VideoCallPrefs(private val kv: KeyValueStorage) {
    var ttl: VideoTtl
        get() = VideoTtl.entries.firstOrNull { it.name == kv.getString(K_TTL) } ?: VideoTtl.DAY
        set(v) = kv.putString(K_TTL, v.name)
    var e2eeOff: Boolean
        get() = kv.getString(K_E2EE_OFF) == "1"
        set(v) = kv.putString(K_E2EE_OFF, if (v) "1" else null)
    var recordingHost: Boolean
        get() = kv.getString(K_REC) == "1"
        set(v) = kv.putString(K_REC, if (v) "1" else null)

    /** The request for a new link. Recording defaults to off; E2EE stays on unless allowed and chosen. */
    fun request(cap: VideoCapability, title: String? = null, contactRef: String? = null) = VideoCallRequest(
        title = title?.trim()?.take(80)?.ifEmpty { null },
        ttlS = ttl.seconds,
        e2ee = !(cap.e2eeOffAllowed && e2eeOff),
        recording = if (recordingHost) VideoRecording.HOST.wire else VideoRecording.OFF.wire,
        contactRef = contactRef,
    )

    private companion object {
        const val K_TTL = "video.ttl"; const val K_E2EE_OFF = "video.e2ee_off"; const val K_REC = "video.rec_host"
    }
}

/** The invite text: short, localised, contains the guest link (which already holds the token and key). */
object VideoInviteText {
    fun compose(lang: String, guestUrl: String): String {
        val body = when (lang.lowercase().take(2)) {
            "it" -> "Ti invito a una videochiamata. Tocca il link per entrare:"
            "fr" -> "Je t'invite à un appel vidéo. Touche le lien pour rejoindre :"
            else -> "I'm inviting you to a video call. Tap the link to join:"
        }
        return "$body $guestUrl"
    }

    /** Digits (and a leading +) only, for `wa.me`. */
    fun waDigits(number: String): String = number.filter { it.isDigit() }
}
