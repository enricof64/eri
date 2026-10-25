package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsStatus
import io.github.enricof64.eri.shared.news.NewsStory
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
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/**
 * Client of ERI News (`/v1/news`, SPEC brain-assist §96.5) for ONE profile:
 * news items, feedback (read/hide/up/down), and status.
 * Always the token's own person (the server has no user_id parameter).
 */
class NewsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun status(): NewsStatus = decode(call { http.get("$baseUrl/v1/news/status") { auth() } }, NewsStatus.serializer())

    suspend fun items(includeLow: Boolean = false, includeHidden: Boolean = false, section: String? = null, limit: Int = 100): NewsPage {
        val params = mutableListOf<String>()
        if (includeLow) params += "include_low=true"
        if (includeHidden) params += "include_hidden=true"
        section?.let { params += "section=${it}" }
        params += "limit=$limit"
        val queryString = params.joinToString("&")
        return decode(call { http.get("$baseUrl/v1/news/items?$queryString") { auth() } }, NewsPage.serializer())
    }

    suspend fun feedback(id: Long, action: String): NewsStory? {
        val body = buildJsonObject {
            put("action", JsonPrimitive(action))
        }
        return try {
            decode(call { http.post("$baseUrl/v1/news/items/$id/feedback") { json(body) } }, NewsStory.serializer())
        } catch (e: BrainApiException) {
            if (e.status == 404) null else throw e
        }
    }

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
