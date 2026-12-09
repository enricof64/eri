// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.crews.Crew
import io.github.enricof64.eri.shared.crews.CrewList
import io.github.enricof64.eri.shared.crews.CrewMessageReply
import io.github.enricof64.eri.shared.crews.CrewRun
import io.github.enricof64.eri.shared.crews.CrewRunStarted
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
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
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/**
 * Crews (brain-assist SPEC §854) of ONE profile: the list, a run, its live state, the human gate and a message to one
 * member. The server is the judge of every rule; a refusal arrives as [BrainApiException] with its code
 * (`crews.off` 404, `crews.auto_confirm_needed` 409, `crews.gate_stale` 409...).
 */
class CrewsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /** The crews of the person; 404 `crews.off` when the server has them off. */
    suspend fun list(): List<Crew> =
        decode(call { http.get("$baseUrl/v1/crews") { auth() } }, CrewList.serializer()).crews

    /** Starts a run of [crewId] for [goal]; the answer is the job to watch. */
    suspend fun run(crewId: String, goal: String): CrewRunStarted =
        decode(call { http.post("$baseUrl/v1/crews/${crewId.encodeURLPathPart()}/runs") { json(buildJsonObject { put("goal", JsonPrimitive(goal)) }.toString()) } },
            CrewRunStarted.serializer())

    /** The live view of a run. */
    suspend fun runView(job: String): CrewRun =
        decode(call { http.get("$baseUrl/v1/crews/runs/${job.encodeURLPathPart()}") { auth() } }, CrewRun.serializer())

    /** Answers a gate. [slot] and [since] are the ones the run view showed: an answer to an older gate decides nothing (409 `crews.gate_stale`). */
    suspend fun gate(job: String, slot: String, since: Double, approve: Boolean, comment: String) {
        call {
            http.post("$baseUrl/v1/crews/runs/${job.encodeURLPathPart()}/gate") {
                json(buildJsonObject {
                    put("slot", JsonPrimitive(slot))
                    put("since", JsonPrimitive(since))
                    put("decision", JsonPrimitive(if (approve) "approve" else "reject"))
                    if (comment.isNotBlank()) put("comment", JsonPrimitive(comment))
                }.toString())
            }
        }
    }

    /** Writes to ONE member of a running crew; the lead is told. */
    suspend fun message(job: String, slot: String, text: String): String =
        decode(call {
            http.post("$baseUrl/v1/crews/runs/${job.encodeURLPathPart()}/members/${slot.encodeURLPathPart()}/message") {
                json(buildJsonObject { put("text", JsonPrimitive(text)) }.toString())
            }
        }, CrewMessageReply.serializer()).reply

    /** The one-time confirmation of the automatic levels (SPEC §854.2). */
    suspend fun confirmAuto(crewId: String): Crew =
        decode(call { http.post("$baseUrl/v1/crews/${crewId.encodeURLPathPart()}/confirm-auto") { auth() } }, Crew.serializer())

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private fun HttpRequestBuilder.json(body: String) {
        auth()
        contentType(ContentType.Application.Json)
        setBody(body)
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
