// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.mail.MailCardApi
import io.github.enricof64.eri.shared.mail.MailCardEnvelope
import io.github.enricof64.eri.shared.mail.MailCardView
import io.github.enricof64.eri.shared.mail.MailCheckBody
import io.github.enricof64.eri.shared.mail.MailCheckResult
import io.github.enricof64.eri.shared.mail.MailRewriteBody
import io.github.enricof64.eri.shared.mail.MailRewriteResult
import io.github.enricof64.eri.shared.mail.MailSendBody
import io.github.enricof64.eri.shared.mail.MailUndoBody
import io.github.enricof64.eri.shared.mail.MailWarning
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.client.statement.readRawBytes
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer

/**
 * The email composer card's calls (SPEC §263): `GET /v1/mail/cards/{id}`, `…/send`, `…/undo`,
 * `…/rewrite`, `…/check`. The person's own interactive session only (a device token): the server
 * answers 403 `mail.person_only` to anything else. [SpaceRules] never adds the work-space header to
 * `/v1/mail`. A nonce is sent in a body and never logged or put in a URL or an error message.
 */
class MailCardsHttp(
    private val baseUrl: String,
    private val token: String,
    private val http: HttpClient,
) : MailCardApi {
    override suspend fun get(id: String): MailCardView =
        decode(call { http.get("$baseUrl${path(id)}") { bearerAuth(token) } }, MailCardEnvelope.serializer()).card

    override suspend fun send(id: String, body: MailSendBody): MailCardView =
        post("${path(id)}/send", BrainJson.encodeToString(MailSendBody.serializer(), body), MailCardEnvelope.serializer()).card

    override suspend fun undo(id: String, body: MailUndoBody): MailCardView =
        post("${path(id)}/undo", BrainJson.encodeToString(MailUndoBody.serializer(), body), MailCardEnvelope.serializer()).card

    override suspend fun rewrite(id: String, body: MailRewriteBody): MailRewriteResult =
        post("${path(id)}/rewrite", BrainJson.encodeToString(MailRewriteBody.serializer(), body), MailRewriteResult.serializer())

    override suspend fun check(id: String, body: MailCheckBody): List<MailWarning> =
        post("${path(id)}/check", BrainJson.encodeToString(MailCheckBody.serializer(), body), MailCheckResult.serializer()).warnings

    override suspend fun attachmentImage(id: String, index: Int, variant: String): ByteArray? {
        if (variant != "thumb" && variant != "page" && variant != "preview") return null
        return try {
            val resp = http.get("$baseUrl${path(id)}/attachments/$index/$variant") { bearerAuth(token) }
            if (resp.status.isSuccess()) resp.readRawBytes() else null
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
    }

    private fun path(id: String) = "/v1/mail/cards/${id.encodeURLPathPart()}"

    private suspend fun <T> post(path: String, json: String, ser: KSerializer<T>): T =
        decode(call {
            http.post("$baseUrl$path") {
                bearerAuth(token)
                contentType(ContentType.Application.Json)
                setBody(json)
            }
        }, ser)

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
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format", e)
        }
    }
}
