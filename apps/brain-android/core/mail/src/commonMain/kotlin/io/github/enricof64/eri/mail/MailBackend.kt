// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/** Why a call failed, in the words the outbox needs: try again later, or give up and say so. */
enum class MailErrorKind { NETWORK, AUTH, RATE, SERVER, NOT_FOUND, REFUSED }

/**
 * A failed call. [code] is the server's stable `mail.*` code, or `network` / `http_<status>`. [message] never carries mail text.
 * REFUSED is permanent (the server understood and said no: writes off, scope missing, bad ids); NETWORK, RATE and SERVER are worth a retry.
 */
class MailError(val kind: MailErrorKind, val code: String, message: String = code, cause: Throwable? = null) : Exception(message, cause) {
    val retryable: Boolean get() = kind == MailErrorKind.NETWORK || kind == MailErrorKind.RATE || kind == MailErrorKind.SERVER
}

/** What the unified inbox is asked for. Empty [accounts] = all of the person's mailboxes. */
data class InboxFilter(
    val accounts: List<String> = emptyList(),
    val unreadOnly: Boolean = false,
    val starredOnly: Boolean = false,
    /** A smart view (`people`, `needs_reply`, `newsletter`, ...), or null for the whole inbox. */
    val view: String? = null,
    /** A folder of the (single) account: its server id (`INBOX` = the Inbox, also when null). */
    val container: String? = null,
) {
    /** Browsing a folder other than the Inbox: online only, never folded into the offline Inbox. */
    val isFolder: Boolean get() = container != null && container != ConversationItem.INBOX
}

/** One operation of a batch: the server takes at most 20 operations and 200 message ids per call. */
data class OutOp(val op: MailOp, val ids: List<String>)

/** The phone's view of the server (docs/dev/eri-mail-core-contract.md). Reads only ever see the server's stored copy, never a provider. */
interface MailBackend {
    suspend fun mailboxes(): List<MailboxInfo>
    /** One value each time the server says the set of the person's mailboxes changed (`mailboxes_changed` on `/v1/mail/events`); the flow ends when the stream does. Nothing by default. */
    fun mailboxEvents(): kotlinx.coroutines.flow.Flow<Unit> = kotlinx.coroutines.flow.emptyFlow()
    suspend fun inbox(filter: InboxFilter, cursor: String?, limit: Int = 50): InboxPage
    suspend fun search(q: String, accounts: List<String>, cursor: String?, limit: Int = 25, container: String? = null): SearchPage
    suspend fun conversation(mailbox: String, cid: String): Conversation
    /** One message with its cleaned text. */
    suspend fun message(mailbox: String, id: String): ThreadMessage
    /** What changed in a mailbox's store since [cursor] (a version counter, not a delta). */
    suspend fun changes(mailbox: String, cursor: Long): ChangesAnswer
    /** Applies [ops] to [mailbox]; [idempotencyKey] makes a retry after a lost answer harmless. */
    suspend fun actions(mailbox: String, ops: List<OutOp>, idempotencyKey: String): ActionsResult

    // ── folders, agents, features ───────────────────────────────────────────────
    suspend fun folders(mailbox: String): List<FolderInfo>
    /** The list of ONE mailbox through its own route (an AI agent's mailbox is not in the unified inbox). Each row is a conversation named by its thread id. */
    suspend fun boxMessages(mailbox: String, container: String?, cursor: String?, limit: Int = 50): InboxPage
    suspend fun boxThread(mailbox: String, threadId: String): Conversation
    suspend fun features(): MailFeatures
    suspend fun contacts(q: String): List<ContactSuggestion>
    /** The sanitised HTML of a message (no script, no network), or null when it has none. */
    suspend fun html(mailbox: String, id: String): String?
    suspend fun attachment(mailbox: String, messageId: String, attachmentId: String): ByteArray

    // ── writing: the server's composer card (it quotes, threads and signs; the app never builds a message) ──
    suspend fun compose(mailbox: String, mode: ComposeMode, messageId: String?, body: String = "", subject: String = ""): ComposeAnswer
    suspend fun cardSend(cardId: String, nonce: String, mode: SendMode, account: String, fields: CardFields): CardView
    suspend fun cardUndo(cardId: String, nonce: String): CardView
    suspend fun cardGet(cardId: String): CardView
    suspend fun cardDiscard(cardId: String, nonce: String)
    /** `POST /v1/mail/cards/{id}/attachments`: one file from the device, the raw bytes with its name; the server scans it and answers the card. */
    suspend fun cardAttach(cardId: String, name: String, bytes: ByteArray): CardView = throw MailError(MailErrorKind.REFUSED, "mail.unsupported")
    /** `DELETE /v1/mail/cards/{id}/attachments/{index}`: takes away a file the person added; the answer is the card (the list closes up). */
    suspend fun cardDetach(cardId: String, index: Int): CardView = throw MailError(MailErrorKind.REFUSED, "mail.unsupported")
    /** `POST /v1/mail/mailboxes/{m}/cards/{id}/carry-attachments`: the files of the forwarded message onto the card. */
    suspend fun cardCarryAttachments(mailbox: String, cardId: String, messageId: String): CarryAnswer = throw MailError(MailErrorKind.REFUSED, "mail.unsupported")

    /** `PATCH /v1/mail/mailboxes/{m}` with only the signature: the text the server puts above the quote of every new message. */
    suspend fun setSignature(mailbox: String, signature: String)

    /** `PATCH /v1/mail/mailboxes/{m}` with only [flag]: the person's own switch. Only [MailboxFlags] calls this, after the person confirmed. */
    suspend fun setMailboxFlag(mailbox: String, flag: MailboxFlag, on: Boolean)

    /** `POST /v1/mail/filter/feedback {account_id, message_id, action}`; only when `features().mailFilter`. */
    suspend fun filterFeedback(accountId: String, messageId: String, action: FilterAction)
    suspend fun filterPolicy(accountId: String): FilterPolicy
    suspend fun setFilterPolicy(policy: FilterPolicy): FilterPolicy

    /** `POST /v1/mail/assist/draft`. Errors: `assist_unavailable` (also `mail.assist_unavailable`) as a [MailError] code. */
    suspend fun assistDraft(req: AssistRequest): AssistResult

    /** `GET /v1/mail/mailboxes/{m}/messages/{id}/unsubscribe`: what the message's headers offer (only when `features().unsubscribe`). */
    suspend fun unsubscribeOffer(mailbox: String, messageId: String): UnsubOffer? = null
    /** `POST` the same path with `{method}`: the person's tap on one method. */
    suspend fun unsubscribe(mailbox: String, messageId: String, method: String): UnsubReply? = null
    /** `GET /v1/mail/senders/card?address=`; only when `features().contacts`. Null = this backend has no address book. */
    suspend fun senderCard(address: String): SenderCard? = null

    /** `GET /v1/mail/mailboxes/{m}/messages/{id}/invite` (only when `features().invites`): the invitation of a message, or null when it has none. */
    suspend fun invite(mailbox: String, messageId: String): InviteInfo? = null
    /** `POST .../invite/answer` (only when `features().inviteAnswers`): a DRAFT card that answers the invitation; it sends nothing. */
    suspend fun inviteAnswer(mailbox: String, messageId: String, response: InviteResponse, organizerConfirmed: Boolean = false): ComposeAnswer? = null

    /** `GET /v1/mail/ai/features`. */
    suspend fun aiFeatures(): AiFeatures = AiFeatures()
    /** `GET` (run = false: the stored summary, no model) or `POST` (run = true, `mode: on_demand`) of `.../threads/{tid}/ai/summary`. */
    suspend fun threadSummary(mailbox: String, threadId: String, run: Boolean, force: Boolean = false): SummaryAnswer? = null
    /** `POST .../threads/{tid}/ai/smart-replies` (only when `aiFeatures().replies`). */
    suspend fun smartReplies(mailbox: String, threadId: String): SmartRepliesAnswer? = null

    /** `POST .../threads/{tid}/ai/reply`: 2-3 drafts written from the WHOLE conversation. Null = this backend has none. */
    suspend fun threadReply(mailbox: String, threadId: String, instruction: String, tone: String, length: String): ThreadReplyAnswer? = null

    /** `GET|POST .../threads/{tid}/ai/extract` (only when `aiFeatures().extract`): dates, tasks and commitments found in the conversation, as proposals. GET reads what is stored; POST asks a model. */
    suspend fun extractProposals(mailbox: String, threadId: String, run: Boolean): ExtractAnswer? = null

    /** `POST .../threads/{tid}/ai/extract/{pid}`: the person's answer to one proposal. Accepting is what creates the event, task or commitment on the server. */
    suspend fun extractDecide(mailbox: String, threadId: String, proposalId: String, accept: Boolean, target: String = ""): ExtractDecision? = null

    /** `GET .../messages/{id}/source`: the headers worth reading and the text, for «Show original». */
    suspend fun messageSource(mailbox: String, messageId: String): MessageSource? = null

    /** `GET .../attachments/{aid}/preview`: a re-encoded picture or PDF page the server already scanned; null when the server has no preview for this file. */
    suspend fun attachmentPreview(mailbox: String, messageId: String, attachmentId: String): ByteArray? = null

    /** `POST .../threads/{tid}/ai/ask` (only when `aiFeatures().ask`): a question about the conversation; read-only. [messageId] focuses one message. */
    suspend fun askThread(mailbox: String, threadId: String, question: String, history: List<AskTurn> = emptyList(), messageId: String? = null): AskAnswer? = null

    /** `POST .../messages/{id}/ai/translate` (only when `aiFeatures().translate`): one message in [lang]; read-only. Null = this backend has none. */
    suspend fun translateMessage(mailbox: String, messageId: String, lang: String): TranslateAnswer? = null

    /** `GET|POST .../messages/{id}/ai/finance-order` (only when `aiFeatures().financeOrder`): [send] asks the server to prepare the order of this message and put ONE approval card on the phone; GET reads where it stands. Null = this backend has none. */
    suspend fun financeOrder(mailbox: String, messageId: String, send: Boolean): FinanceOrderAnswer? = null

    /** `GET /v1/mail/mailboxes/{m}/messages/{id}/signals` (only when `features().signals`): facts about the message, never a verdict. */
    suspend fun signals(mailbox: String, messageId: String): List<MessageSignal> = emptyList()

    /** `GET .../mailboxes/{m}/threads/{id}/agent-audit` (an agent's mailbox only): {message id: what the agent did}. Empty = this backend has none. */
    suspend fun agentAudit(mailbox: String, threadId: String): Map<String, AgentAudit> = emptyMap()

    // ── saved searches, reply templates, labels (the inbox and search extras; every default is «this backend has none») ──

    /** `GET /v1/mail/saved-searches` (only when `features().savedSearches`). */
    suspend fun savedSearches(): List<SavedSearch> = emptyList()
    suspend fun saveSearch(name: String, text: String): SavedSearch? = null
    /** `PUT /v1/mail/saved-searches/{id}`: a new name (the text is sent again, unchanged). */
    suspend fun renameSavedSearch(id: String, name: String, text: String): SavedSearch? = null
    suspend fun deleteSavedSearch(id: String) {}

    /** `GET /v1/mail/templates` (only when `features().templates`). */
    suspend fun templates(): List<MailTemplate> = emptyList()
    /** Creates a template ([id] null) or replaces one. */
    suspend fun saveTemplate(id: String?, name: String, subject: String, body: String): MailTemplate? = null
    suspend fun deleteTemplate(id: String) {}
    /** `POST /v1/mail/templates/{id}/fill`: the text with the server's variables filled in; nothing is sent. */
    suspend fun fillTemplate(id: String, recipientName: String, myName: String): FilledTemplate? = null

    /**
     * Puts [label] (a label id from `folders()` of kind `label`) on, or takes it off, the messages [ids] of [mailbox]: the server's
     * `label_add` / `label_remove` through the same organise route (and the same three conditions) as every other change; the answer carries the undo id.
     */
    suspend fun labelAction(mailbox: String, ids: List<String>, label: String, add: Boolean, idempotencyKey: String): ActionsResult =
        throw MailError(MailErrorKind.REFUSED, "mail.write_unsupported")
    /** `POST /mailboxes/{m}/actions/{undo_id}/undo`. */
    suspend fun undoActions(mailbox: String, undoId: String) { throw MailError(MailErrorKind.REFUSED, "mail.write_unsupported") }

    // ── attachments into ERI Files (SPEC 941.3.8; every default is «this backend has none») ──

    /** `GET /v1/mail/filing`: is «save in ERI Files» on for this server. */
    suspend fun filingAvailable(): Boolean = false
    /** `POST .../messages/{id}/filing`: one proposal per useful attachment. It proposes only; nothing is saved. */
    suspend fun filingPropose(mailbox: String, messageId: String): FilingProposals? = null
    /** `GET /v1/mail/filing/tree`: the folders the person can write to, for «Another folder». */
    suspend fun filingTree(): FilingTree? = null
    /** `POST .../filing/{pid}/approve`: the person's tap. [folder] is a folder id; [toSort] saves into the «To sort» folder instead. */
    suspend fun filingApprove(mailbox: String, proposalId: String, nonce: String, folder: String?, toSort: Boolean): FilingItem? = null
    /** `POST .../filing/{pid}/undo`: the saved file goes to the Files trash. */
    suspend fun filingUndo(mailbox: String, proposalId: String, nonce: String): FilingItem? = null
}
