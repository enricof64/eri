// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import io.github.enricof64.eri.shared.appsettings.AppSettingsView
import io.github.enricof64.eri.shared.appsettings.DeviceSettingsReport
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException

/** Client of `/v1/app/settings` (SPEC brain-assist §182) for ONE profile. */
class AppSettingsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun view(): AppSettingsView = decode(call { http.get("$baseUrl/v1/app/settings") { bearerAuth(token) } })

    /** Only the non-null fields of [patch] change. */
    suspend fun put(patch: AppSettingsValues): AppSettingsView = decode(call {
        http.put("$baseUrl/v1/app/settings") {
            bearerAuth(token)
            contentType(ContentType.Application.Json)
            setBody(BrainJson.encodeToString(AppSettingsValues.serializer(), patch))
        }
    })

    suspend fun report(deviceId: String, report: DeviceSettingsReport) {
        call {
            http.put("$baseUrl/v1/app/settings/devices/${deviceId.encodeURLPathPart()}") {
                bearerAuth(token)
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(DeviceSettingsReport.serializer(), report))
            }
        }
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

    private suspend fun decode(resp: HttpResponse): AppSettingsView {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(AppSettingsView.serializer(), text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}
