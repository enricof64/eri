// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.agenda.AgendaBrief
import io.github.enricof64.eri.shared.agenda.AgendaPrefs
import io.github.enricof64.eri.shared.agenda.AgendaTonight
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.PhoneEventsUpload
import io.github.enricof64.eri.shared.agenda.PhoneUploadStatus
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/**
 * Client of ERI Agenda (`/v1/agenda`, SPEC brain-assist §35) for ONE profile:
 * the brief's preferences, the phone's work-calendar upload, «send now».
 * Always the token's own person (the server has no user_id parameter).
 */
class AgendaApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun prefs(): AgendaPrefs = decode(call { http.get("$baseUrl/v1/agenda/prefs") { auth() } }, AgendaPrefs.serializer())

    /** Partial update: only the non-null arguments are sent. */
    suspend fun updatePrefs(
        enabled: Boolean? = null,
        time: String? = null,
        days: List<Int>? = null,
        sections: List<String>? = null,
        phoneCalendar: Boolean? = null,
        /** SPEC §56: work info in the personal morning brief (owner decision 1, off by default). */
        workInBrief: Boolean? = null,
    ): AgendaPrefs {
        val body = buildJsonObject {
            enabled?.let { put("enabled", JsonPrimitive(it)) }
            time?.let { put("time", JsonPrimitive(it)) }
            days?.let { d -> put("days", JsonArray(d.map { JsonPrimitive(it) })) }
            sections?.let { s -> put("sections", JsonArray(s.map { JsonPrimitive(it) })) }
            phoneCalendar?.let { put("phone_calendar", JsonPrimitive(it)) }
            workInBrief?.let { put("work_in_brief", JsonPrimitive(it)) }
        }
        return decode(call { http.put("$baseUrl/v1/agenda/prefs") { json(body) } }, AgendaPrefs.serializer())
    }

    /** The phone's events for the next brief (kept in the server's memory only, then dropped). */
    suspend fun uploadPhoneEvents(upload: PhoneEventsUpload): PhoneUploadStatus {
        val body = BrainJson.encodeToJsonElement(PhoneEventsUpload.serializer(), upload) as JsonObject
        return decode(call { http.post("$baseUrl/v1/agenda/phone-events") { json(body) } }, PhoneUploadStatus.serializer())
    }

    /** `send = false`: preview, nothing sent; `true`: deliver now (at most once a minute). */
    suspend fun brief(send: Boolean): AgendaBrief {
        val body = buildJsonObject { put("send", JsonPrimitive(send)) }
        return decode(call { http.post("$baseUrl/v1/agenda/brief") { json(body) } }, AgendaBrief.serializer())
    }

    /** Tonight’s dinner (ERI Chef) for the «Oggi» widget; null when the server does not have it yet (404). */
    suspend fun tonight(): AgendaTonight? = try {
        decode(call { http.get("$baseUrl/v1/agenda/tonight") { auth() } }, AgendaTonight.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404) null else throw e
    }

    /**
     * The «Briefing» of the «ERI Brain» widget (SPEC §177). [deviceId] (the
     * phone's push id) asks the server for a data-only push when today's
     * agenda changes.
     */
    suspend fun widget(deviceId: String? = null): AgendaWidgetDay =
        decode(call {
            http.get("$baseUrl/v1/agenda/widget") {
                auth()
                deviceId?.let { parameter("device_id", it) }
            }
        }, AgendaWidgetDay.serializer())

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private fun HttpRequestBuilder.json(o: JsonObject) {
        auth()
        contentType(ContentType.Application.Json)
        setBody(o.toString())
    }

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
            throw BrainApiException(
                status = resp.status.value,
                code = detail?.code ?: "http_${resp.status.value}",
                message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
            )
        }
        return resp
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}
