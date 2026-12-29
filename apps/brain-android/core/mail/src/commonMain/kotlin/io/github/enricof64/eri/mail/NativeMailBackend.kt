// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.prepareGet
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsChannel
import io.ktor.client.statement.bodyAsText
import io.ktor.utils.io.readUTF8Line
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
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

    /** The server-sent stream of `/v1/mail/events`, read line by line; only `mailboxes_changed` is passed on (counts only on the wire). A server with events off answers 404: the flow just ends. */
    override fun mailboxEvents(): Flow<Unit> = flow {
        http.prepareGet(base) { bearer(); header("Accept", "text/event-stream"); url { appendPathSegments("v1", "mail", "events") } }.execute { resp ->
            if (!resp.status.isSuccess()) return@execute
            val ch = resp.bodyAsChannel()
            var event = ""
            while (true) {
                val line = ch.readUTF8Line() ?: break
                when {
                    line.startsWith("event:") -> event = line.removePrefix("event:").trim()
                    line.isEmpty() -> { if (event == "mailboxes_changed") emit(Unit); event = "" }
                }
            }
        }
    }

    override suspend fun inbox(filter: InboxFilter, cursor: String?, limit: Int): InboxPage =
        call(InboxPage.serializer(), { http.get(base) {
            bearer(); url { appendPathSegments("v1", "mail", "inbox") }
            filter.accounts.forEach { parameter("account", it) }
            if (filter.unreadOnly) parameter("unread", "true")
            if (filter.starredOnly) parameter("starred", "true")
            filter.view?.let { parameter("view", it) }
            filter.container?.let { parameter("container", it) }
            cursor?.let { parameter("cursor", it) }
            parameter("limit", limit.coerceIn(1, 100))
        } })

    override suspend fun search(q: String, accounts: List<String>, cursor: String?, limit: Int, container: String?): SearchPage =
        call(SearchPage.serializer(), { http.get(base) {
            bearer(); url { appendPathSegments("v1", "mail", "search") }
            parameter("q", q.take(500))
            accounts.forEach { parameter("account", it) }
            parameter("sort", "date")
            container?.let { parameter("container", it) }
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

    override suspend fun folders(mailbox: String): List<FolderInfo> = get(FoldersAnswer.serializer(), "mailboxes", mailbox, "folders").containers

    override suspend fun boxMessages(mailbox: String, container: String?, cursor: String?, limit: Int): InboxPage {
        checkSegment(mailbox)
        val page = call(BoxPage.serializer(), { http.get(base) {
            bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox, "messages") }
            container?.let { parameter("container", it) }
            cursor?.let { parameter("cursor", it) }
            parameter("limit", limit.coerceIn(1, 100))
        } })
        return InboxPage(page.items.map { it.toItem(mailbox) }, page.nextCursor)
    }

    override suspend fun boxThread(mailbox: String, threadId: String): Conversation {
        val t = get(BoxThread.serializer(), "mailboxes", mailbox, "threads", threadId)
        return Conversation(threadId, AccountChip(id = mailbox), t.messages)
    }

    override suspend fun features(): MailFeatures = get(MailFeatures.serializer(), "features")

    override suspend fun contacts(q: String): List<ContactSuggestion> {
        if (q.trim().length < 2) return emptyList()
        return call(ContactsAnswer.serializer(), { http.get(base) { bearer(); url { appendPathSegments("v1", "mail", "contacts", "suggest") }; parameter("q", q.trim().take(80)) } }).contacts
    }

    override suspend fun html(mailbox: String, id: String): String? {
        checkSegment(mailbox); checkSegment(id)
        return try {
            val resp = http.get(base) { bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox, "messages", id, "html") } }
            when {
                resp.status.value == 404 -> null
                !resp.status.isSuccess() -> throw failure(resp.status.value, resp.bodyAsText())
                else -> resp.bodyAsText()
            }
        } catch (e: CancellationException) { throw e } catch (e: MailError) { throw e } catch (e: Exception) { throw MailError(MailErrorKind.NETWORK, "network", cause = e) }
    }

    override suspend fun attachment(mailbox: String, messageId: String, attachmentId: String): ByteArray {
        checkSegment(mailbox); checkSegment(messageId); checkSegment(attachmentId)
        return try {
            val resp = http.get(base) { bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox, "messages", messageId, "attachments", attachmentId, "download") } }
            if (!resp.status.isSuccess()) throw failure(resp.status.value, resp.bodyAsText())
            resp.body<ByteArray>()
        } catch (e: CancellationException) { throw e } catch (e: MailError) { throw e } catch (e: Exception) { throw MailError(MailErrorKind.NETWORK, "network", cause = e) }
    }

    override suspend fun compose(mailbox: String, mode: ComposeMode, messageId: String?, body: String, subject: String): ComposeAnswer {
        checkSegment(mailbox); messageId?.let(::checkSegment)
        return postJson(ComposeAnswer.serializer(), buildJsonObject {
            put("mode", mode.wire); messageId?.let { put("message_id", it) }
            if (body.isNotBlank()) put("body", body.take(4000)); if (subject.isNotBlank()) put("subject", subject.take(200))
        }, "mailboxes", mailbox, "compose")
    }

    override suspend fun cardSend(cardId: String, nonce: String, mode: SendMode, account: String, fields: CardFields): CardView {
        checkCard(cardId)
        return postJson(CardAnswer.serializer(), buildJsonObject {
            put("nonce", nonce); put("mode", mode.wire); if (account.isNotBlank()) put("account", account)
            put("fields", buildJsonObject {
                put("to", JsonArray(fields.to.map(::JsonPrimitive))); put("cc", JsonArray(fields.cc.map(::JsonPrimitive)))
                if (fields.bcc.isNotEmpty()) put("bcc", JsonArray(fields.bcc.map(::JsonPrimitive)))
                put("subject", fields.subject); put("body", fields.body)
                if (fields.from.isNotBlank()) put("from", fields.from)
                fields.rev?.let { put("rev", it) }
            })
        }, "cards", cardId, "send").card
    }

    override suspend fun cardUndo(cardId: String, nonce: String): CardView {
        checkCard(cardId)
        return postJson(CardAnswer.serializer(), buildJsonObject { put("nonce", nonce) }, "cards", cardId, "undo").card
    }

    override suspend fun cardGet(cardId: String): CardView { checkCard(cardId); return get(CardAnswer.serializer(), "cards", cardId).card }

    override suspend fun cardAttach(cardId: String, name: String, bytes: ByteArray): CardView {
        checkCard(cardId)
        return call(CardAnswer.serializer(), { http.post(base) {
            bearer(); url { appendPathSegments("v1", "mail", "cards", cardId, "attachments") }
            // the name travels in a header, percent-encoded (it may hold any character); the bytes are the body
            header("X-Filename", encodeName(name))
            contentType(ContentType.Application.OctetStream); setBody(bytes)
        } }).card
    }

    override suspend fun cardDetach(cardId: String, index: Int): CardView {
        checkCard(cardId)
        if (index < 0 || index > 999) throw MailError(MailErrorKind.REFUSED, "mail.bad_ids")
        return call(CardAnswer.serializer(), { http.delete(base) { bearer(); url { appendPathSegments("v1", "mail", "cards", cardId, "attachments", index.toString()) } } }).card
    }

    override suspend fun cardCarryAttachments(mailbox: String, cardId: String, messageId: String): CarryAnswer {
        checkCard(cardId)
        return postJson(CarryAnswer.serializer(), buildJsonObject { put("message_id", messageId) }, "mailboxes", mailbox, "cards", cardId, "carry-attachments")
    }

    override suspend fun cardDiscard(cardId: String, nonce: String) {
        checkCard(cardId)
        postJson(DiscardAnswer.serializer(), buildJsonObject { put("nonce", nonce) }, "cards", cardId, "discard")
    }

    override suspend fun setSignature(mailbox: String, signature: String) {
        checkSegment(mailbox)
        call(DiscardAnswer.serializer(), { http.patch(base) {
            bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox) }
            contentType(ContentType.Application.Json); setBody(buildJsonObject { put("signature", signature.take(1500)) }.toString())
        } })
    }

    override suspend fun setMailboxFlag(mailbox: String, flag: MailboxFlag, on: Boolean) {
        checkSegment(mailbox)
        call(DiscardAnswer.serializer(), { http.patch(base) {
            bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox) }
            contentType(ContentType.Application.Json); setBody(buildJsonObject { put(flag.wire, on) }.toString())
        } })
    }

    override suspend fun filterFeedback(accountId: String, messageId: String, action: FilterAction) {
        checkSegment(accountId); checkSegment(messageId)
        postJson(DiscardAnswer.serializer(), buildJsonObject { put("account_id", accountId); put("message_id", messageId); put("action", action.wire) }, "filter", "feedback")
    }

    override suspend fun filterPolicy(accountId: String): FilterPolicy {
        checkSegment(accountId)
        return call(FilterPolicy.serializer(), { http.get(base) { bearer(); url { appendPathSegments("v1", "mail", "filter", "policy") }; parameter("account_id", accountId) } })
    }

    override suspend fun setFilterPolicy(policy: FilterPolicy): FilterPolicy {
        checkSegment(policy.accountId)
        return call(FilterPolicy.serializer(), { http.put(base) {
            bearer(); url { appendPathSegments("v1", "mail", "filter", "policy") }
            contentType(ContentType.Application.Json)
            setBody(buildJsonObject { put("account_id", policy.accountId); put("mode", policy.mode); put("notify", policy.notify) }.toString())
        } })
    }

    override suspend fun assistDraft(req: AssistRequest): AssistResult {
        checkSegment(req.accountId); req.messageId?.let(::checkSegment)
        return postJson(AssistResult.serializer(), assistBody(req), "assist", "draft")
    }

    override suspend fun unsubscribeOffer(mailbox: String, messageId: String): UnsubOffer? =
        get(UnsubOffer.serializer(), "mailboxes", mailbox, "messages", messageId, "unsubscribe")

    override suspend fun unsubscribe(mailbox: String, messageId: String, method: String): UnsubReply? {
        if (method != "one_click" && method != "mailto") throw MailError(MailErrorKind.REFUSED, "mail.unsubscribe_bad_method")
        return postJson(UnsubReply.serializer(), buildJsonObject { put("method", method) }, "mailboxes", mailbox, "messages", messageId, "unsubscribe")
    }

    override suspend fun senderCard(address: String): SenderCard? {
        val a = SenderCards.key(address)
        if (a.isEmpty()) return null
        return call(SenderCard.serializer(), { http.get(base) { bearer(); url { appendPathSegments("v1", "mail", "senders", "card") }; parameter("address", a) } })
    }

    override suspend fun invite(mailbox: String, messageId: String): InviteInfo? =
        get(InviteEnvelope.serializer(), "mailboxes", mailbox, "messages", messageId, "invite").invite

    override suspend fun inviteAnswer(mailbox: String, messageId: String, response: InviteResponse, organizerConfirmed: Boolean): ComposeAnswer =
        postJson(ComposeAnswer.serializer(), buildJsonObject { put("response", response.wire); if (organizerConfirmed) put("organizer_confirmed", true) }, "mailboxes", mailbox, "messages", messageId, "invite", "answer")

    override suspend fun filingAvailable(): Boolean = try { get(FilingStatus.serializer(), "filing").available } catch (e: MailError) { false }

    override suspend fun filingPropose(mailbox: String, messageId: String): FilingProposals =
        postJson(FilingProposals.serializer(), buildJsonObject { }, "mailboxes", mailbox, "messages", messageId, "filing")

    override suspend fun filingTree(): FilingTree = get(FilingTree.serializer(), "filing", "tree")

    override suspend fun filingApprove(mailbox: String, proposalId: String, nonce: String, folder: String?, toSort: Boolean): FilingItem =
        postJson(FilingItem.serializer(), buildJsonObject { put("nonce", nonce); if (toSort) put("to_sort", true) else if (folder != null) put("folder", folder) }, "mailboxes", mailbox, "filing", proposalId, "approve")

    override suspend fun filingUndo(mailbox: String, proposalId: String, nonce: String): FilingItem =
        postJson(FilingItem.serializer(), buildJsonObject { put("nonce", nonce) }, "mailboxes", mailbox, "filing", proposalId, "undo")

    override suspend fun aiFeatures(): AiFeatures = get(AiFeatures.serializer(), "ai", "features")

    override suspend fun threadSummary(mailbox: String, threadId: String, run: Boolean, force: Boolean): SummaryAnswer =
        if (!run) get(SummaryAnswer.serializer(), "mailboxes", mailbox, "threads", threadId, "ai", "summary")
        else postJson(SummaryAnswer.serializer(), buildJsonObject { put("mode", "on_demand"); if (force) put("force", true) }, "mailboxes", mailbox, "threads", threadId, "ai", "summary")

    override suspend fun smartReplies(mailbox: String, threadId: String): SmartRepliesAnswer =
        postJson(SmartRepliesAnswer.serializer(), buildJsonObject { }, "mailboxes", mailbox, "threads", threadId, "ai", "smart-replies")

    override suspend fun threadReply(mailbox: String, threadId: String, instruction: String, tone: String, length: String): ThreadReplyAnswer =
        postJson(ThreadReplyAnswer.serializer(), buildJsonObject { put("instruction", instruction.take(500)); put("tone", tone); put("length", length); put("variants", 2) }, "mailboxes", mailbox, "threads", threadId, "ai", "reply")

    override suspend fun askThread(mailbox: String, threadId: String, question: String, history: List<AskTurn>, messageId: String?): AskAnswer =
        postJson(AskAnswer.serializer(), buildJsonObject {
            put("question", question)
            if (history.isNotEmpty()) put("history", buildJsonArray { history.takeLast(6).forEach { t -> add(buildJsonObject { put("role", t.role); put("text", t.text) }) } })
            if (!messageId.isNullOrEmpty()) put("message_id", messageId)
        }, "mailboxes", mailbox, "threads", threadId, "ai", "ask")

    override suspend fun translateMessage(mailbox: String, messageId: String, lang: String): TranslateAnswer =
        postJson(TranslateAnswer.serializer(), buildJsonObject { if (lang.isNotBlank()) put("lang", lang) }, "mailboxes", mailbox, "messages", messageId, "ai", "translate")

    override suspend fun financeOrder(mailbox: String, messageId: String, send: Boolean): FinanceOrderAnswer =
        if (!send) get(FinanceOrderAnswer.serializer(), "mailboxes", mailbox, "messages", messageId, "ai", "finance-order")
        else postJson(FinanceOrderAnswer.serializer(), buildJsonObject { }, "mailboxes", mailbox, "messages", messageId, "ai", "finance-order")

    override suspend fun extractProposals(mailbox: String, threadId: String, run: Boolean): ExtractAnswer =
        if (!run) get(ExtractAnswer.serializer(), "mailboxes", mailbox, "threads", threadId, "ai", "extract")
        else postJson(ExtractAnswer.serializer(), buildJsonObject { }, "mailboxes", mailbox, "threads", threadId, "ai", "extract")

    override suspend fun extractDecide(mailbox: String, threadId: String, proposalId: String, accept: Boolean, target: String): ExtractDecision =
        postJson(ExtractDecision.serializer(), buildJsonObject { put("action", if (accept) "accept" else "dismiss"); if (accept && target.isNotBlank()) put("target", target) }, "mailboxes", mailbox, "threads", threadId, "ai", "extract", proposalId)

    override suspend fun messageSource(mailbox: String, messageId: String): MessageSource =
        MessageSource.of(get(MessageSourceWire.serializer(), "mailboxes", mailbox, "messages", messageId, "source"))

    override suspend fun attachmentPreview(mailbox: String, messageId: String, attachmentId: String): ByteArray? {
        checkSegment(mailbox); checkSegment(messageId); checkSegment(attachmentId)
        return try {
            val resp = http.get(base) { bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox, "messages", messageId, "attachments", attachmentId, "preview") } }
            if (resp.status.value == 404 || resp.status.value == 422) return null
            if (!resp.status.isSuccess()) throw failure(resp.status.value, resp.bodyAsText())
            resp.body<ByteArray>()
        } catch (e: CancellationException) { throw e } catch (e: MailError) { throw e } catch (e: Exception) { throw MailError(MailErrorKind.NETWORK, "network", cause = e) }
    }

    override suspend fun signals(mailbox: String, messageId: String): List<MessageSignal> =
        get(SignalsAnswer.serializer(), "mailboxes", mailbox, "messages", messageId, "signals").signals

    override suspend fun agentAudit(mailbox: String, threadId: String): Map<String, AgentAudit> =
        get(AgentAuditAnswer.serializer(), "mailboxes", mailbox, "threads", threadId, "agent-audit").audit

    override suspend fun savedSearches(): List<SavedSearch> = get(SavedAnswer.serializer(), "saved-searches").saved

    override suspend fun saveSearch(name: String, text: String): SavedSearch =
        postJson(SavedSearch.serializer(), buildJsonObject { put("name", name.take(80)); put("text", text.take(500)) }, "saved-searches")

    override suspend fun renameSavedSearch(id: String, name: String, text: String): SavedSearch = send(SavedSearch.serializer(), true, buildJsonObject { put("name", name.take(80)); put("text", text.take(500)) }, "saved-searches", id)

    override suspend fun deleteSavedSearch(id: String) { send(DiscardAnswer.serializer(), false, null, "saved-searches", id) }

    override suspend fun templates(): List<MailTemplate> = get(TemplatesAnswer.serializer(), "templates").templates

    override suspend fun saveTemplate(id: String?, name: String, subject: String, body: String): MailTemplate {
        val b = buildJsonObject { put("name", name.take(160)); put("subject", subject.take(400)); put("body", body.take(16000)) }
        return if (id == null) postJson(MailTemplate.serializer(), b, "templates") else send(MailTemplate.serializer(), true, b, "templates", id)
    }

    override suspend fun deleteTemplate(id: String) { send(DiscardAnswer.serializer(), false, null, "templates", id) }

    override suspend fun fillTemplate(id: String, recipientName: String, myName: String): FilledTemplate =
        postJson(FilledTemplate.serializer(), buildJsonObject { put("name", recipientName.take(200)); put("me", myName.take(200)) }, "templates", id, "fill")

    override suspend fun labelAction(mailbox: String, ids: List<String>, label: String, add: Boolean, idempotencyKey: String): ActionsResult {
        checkSegment(mailbox)
        if (ids.isEmpty() || ids.size > 200 || ids.any { !ID.matches(it) } || label.length > 300 || !ID.matches(label)) throw MailError(MailErrorKind.REFUSED, "mail.bad_ids")
        return call(ActionsResult.serializer(), { http.post(base) {
            bearer(); url { appendPathSegments("v1", "mail", "mailboxes", mailbox, "actions") }
            header("Idempotency-Key", idempotencyKey.take(80))
            contentType(ContentType.Application.Json)
            setBody(labelBody(ids, label, add).toString())
        } })
    }

    override suspend fun undoActions(mailbox: String, undoId: String) {
        postJson(ActionsResult.serializer(), buildJsonObject { }, "mailboxes", mailbox, "actions", undoId, "undo")
    }

    /** PUT (with a body) or DELETE on a path of the contract. */
    private suspend fun <T> send(s: KSerializer<T>, put: Boolean, body: JsonObject?, vararg segments: String): T {
        segments.forEach(::checkSegment)
        return call(s, { if (put) http.put(base) {
            bearer(); url { appendPathSegments("v1", "mail", *segments) }
            contentType(ContentType.Application.Json); setBody((body ?: buildJsonObject { }).toString())
        } else http.delete(base) { bearer(); url { appendPathSegments("v1", "mail", *segments) } } })
    }

    private suspend fun <T> postJson(s: KSerializer<T>, body: JsonObject, vararg segments: String): T {
        segments.forEach(::checkSegment)
        return call(s, { http.post(base) {
            bearer(); url { appendPathSegments("v1", "mail", *segments) }
            contentType(ContentType.Application.Json); setBody(body.toString())
        } })
    }

    private fun checkCard(id: String) { if (!CARD.matches(id)) throw MailError(MailErrorKind.REFUSED, "mail.bad_ids") }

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
        private val CARD = Regex("^mc_[0-9a-f]{32}$")

        /** A file name for the `X-Filename` header: UTF-8 percent-encoded, nothing but unreserved characters (the server decodes it and cleans it again). */
        fun encodeName(name: String): String {
            val sb = StringBuilder()
            for (b in name.trim().take(200).encodeToByteArray()) {
                val c = b.toInt() and 0xff
                if ((c in 'a'.code..'z'.code) || (c in 'A'.code..'Z'.code) || (c in '0'.code..'9'.code) || c == '.'.code || c == '-'.code || c == '_'.code) sb.append(c.toChar())
                else sb.append('%').append("0123456789ABCDEF"[c shr 4]).append("0123456789ABCDEF"[c and 15])
            }
            return sb.toString()
        }

        /** The body of `POST /v1/mail/assist/draft`: only the contract's keys, optional ones left out when empty. */
        fun assistBody(r: AssistRequest): JsonObject = buildJsonObject {
            put("account_id", r.accountId); put("mode", r.mode.wire)
            r.messageId?.let { put("message_id", it) }
            if (r.instruction.isNotBlank()) put("instruction", r.instruction.take(1000))
            r.tone?.let { put("tone", it.wire) }
            if (r.currentText.isNotBlank()) put("current_text", r.currentText.take(8000))
        }

        /** `label_add` / `label_remove` of one label on several messages: one operation with a `target`. */
        fun labelBody(ids: List<String>, label: String, adding: Boolean): JsonObject = buildJsonObject {
            put("ops", buildJsonArray { add(buildJsonObject { put("op", if (adding) "label_add" else "label_remove"); put("message_ids", JsonArray(ids.map(::JsonPrimitive))); put("target", label) }) })
        }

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
                code == "assist_unavailable" || code == "mail.assist_unavailable" -> MailErrorKind.SERVER
                status == 404 -> MailErrorKind.NOT_FOUND
                status in 400..499 -> MailErrorKind.REFUSED           // 403 write_off / write_disabled, 409 scope_needed / needs_reauth, 422 bad ids
                else -> MailErrorKind.SERVER
            }
            val code2 = if (code == "assist_unavailable") "mail.assist_unavailable" else code
            return MailError(kind, code2.ifBlank { "http_$status" }, "mail request failed ($status)")
        }
    }
}
