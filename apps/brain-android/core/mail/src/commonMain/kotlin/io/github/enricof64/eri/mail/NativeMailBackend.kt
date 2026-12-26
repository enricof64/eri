// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.appendPathSegments
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** The HTTP client of `/v1/mail/…` on the ERI server (bearer token of the profile). Only the paths of the contract are built here. */
class NativeMailBackend(serverUrl: String, private val token: String, private val http: HttpClient) : MailBackend {
    private val base: String = normalizeServerUrl(serverUrl)

    override suspend fun mailboxes(): List<MailboxInfo> = get(MailboxesAnswer.serializer(), "mailboxes").mailboxes

    override suspend fun inbox(filter: InboxFilter, cursor: String?, limit: Int): InboxPage =
        call(InboxPage.serializer(), { http.get(base) {
            bearer(); url { appendPathSegments("v1", "mail", "inbox") }
            filter.accounts.forEach { parameter("account", it) }
            if (filter.unreadOnly) parameter("unread", "true")
            if (filter.starredOnly) parameter("starred", "true")
            filter.view?.let { parameter("view", it) }
            cursor?.let { parameter("cursor", it) }
            parameter("limit", limit.coerceIn(1, 100))
        } })

    override suspend fun search(q: String, accounts: List<String>, cursor: String?, limit: Int): SearchPage =
        call(SearchPage.serializer(), { http.get(base) {
            bearer(); url { appendPathSegments("v1", "mail", "search") }
            parameter("q", q.take(500))
            accounts.forEach { parameter("account", it) }
            parameter("sort", "date")
            cursor?.let { parameter("cursor", it) }
            parameter("limit", limit.coerceIn(1, 100))
        } })

    override suspend fun conversation(mailbox: String, cid: String): Conversation = get(Conversation.serializer(), "conversations", mailbox, cid)

    override suspend fun message(mailbox: String, id: String): ThreadMessage = get(ThreadMessage.serializer(), "mailboxes", mailbox, "messages", id)

    override suspend fun changes(mailbox: String, cursor: Long): ChangesAnswer {
        checkSegment(mailbox)
        return call(ChangesAnswer.serializer(), { http.get(base) { bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox, "changes") }; parameter("cursor", cursor) } })
    }

    override suspend fun actions(mailbox: String, ops: List<OutOp>, idempotencyKey: String): ActionsResult {
        checkSegment(mailbox)
        if (ops.size > 20 || ops.sumOf { it.ids.size } > 200 || ops.any { o -> o.ids.isEmpty() || o.ids.any { !ID.matches(it) } }) throw MailError(MailErrorKind.REFUSED, "mail.bad_ids")
        return call(ActionsResult.serializer(), { http.post(base) {
            bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox, "actions") }
            header("Idempotency-Key", idempotencyKey.take(80))
            contentType(ContentType.Application.Json)
            setBody(actionsBody(ops).toString())
        } })
    }

    private suspend fun <T> get(s: KSerializer<T>, vararg segments: String): T {
        segments.forEach(::checkSegment)
        return call(s, { http.get(base) { bearer(); url { appendPathSegments("v1", "mail", *segments) } } })
    }

    private fun io.ktor.client.request.HttpRequestBuilder.bearer() = bearerAuth(token)

    private suspend fun <T> call(s: KSerializer<T>, request: suspend () -> HttpResponse): T {
        val text = try {
            val resp = request()
            val body = resp.bodyAsText()
            if (!resp.status.isSuccess()) throw failure(resp.status.value, body)
            body
        } catch (e: CancellationException) {
            throw e
        } catch (e: MailError) {
            throw e
        } catch (e: Exception) {
            throw MailError(MailErrorKind.NETWORK, "network", e::class.simpleName ?: "network error", e)
        }
        return try { BrainJson.decodeFromString(s, text) } catch (e: Exception) {
            // an answer that is not the mail API's JSON: another service on that address, or a proxy page
            throw MailError(MailErrorKind.SERVER, "bad_answer", "unexpected answer", e)
        }
    }

    /** An id from the server goes into a URL path: only the characters the contract allows, never `.` or `..`. */
    private fun checkSegment(s: String) { if (!ID.matches(s) || s == "." || s == "..") throw MailError(MailErrorKind.REFUSED, "mail.bad_ids") }

    companion object {
        private val ID = Regex("^[A-Za-z0-9_.:~=-]{1,300}$")

        /** The body of `POST /mailboxes/{m}/actions`: `{"ops":[{"op","message_ids"}]}`, nothing else. */
        fun actionsBody(ops: List<OutOp>): JsonObject = buildJsonObject {
            put("ops", buildJsonArray { ops.forEach { o -> add(buildJsonObject { put("op", o.op.wire); put("message_ids", JsonArray(o.ids.map(::JsonPrimitive))) }) } })
        }

        /** Status and the server's code to a [MailError] (the codes of docs/dev/eri-mail-core-contract.md and `write/actions.py`). */
        fun failure(status: Int, body: String): MailError {
            val code = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), body).error?.code }.getOrNull().orEmpty()
            val kind = when {
                status == 401 -> MailErrorKind.AUTH
                status == 429 || code == "mail.rate" || code == "mail.rate_limited" -> MailErrorKind.RATE
                status == 404 -> MailErrorKind.NOT_FOUND
                status in 400..499 -> MailErrorKind.REFUSED           // 403 write_off / write_disabled, 409 scope_needed / needs_reauth, 422 bad ids
                else -> MailErrorKind.SERVER
            }
            return MailError(kind, code.ifBlank { "http_$status" }, "mail request failed ($status)")
        }
    }
}
