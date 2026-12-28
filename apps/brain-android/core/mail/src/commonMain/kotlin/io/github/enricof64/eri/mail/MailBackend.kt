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
    suspend fun extractDecide(mailbox: String, threadId: String, proposalId: String, accept: Boolean): ExtractDecision? = null

    /** `GET .../messages/{id}/source`: the headers worth reading and the text, for «Show original». */
    suspend fun messageSource(mailbox: String, messageId: String): MessageSource? = null

    /** `GET .../attachments/{aid}/preview`: a re-encoded picture or PDF page the server already scanned; null when the server has no preview for this file. */
    suspend fun attachmentPreview(mailbox: String, messageId: String, attachmentId: String): ByteArray? = null

    /** `POST .../threads/{tid}/ai/ask` (only when `aiFeatures().ask`): a question about the conversation; read-only. [messageId] focuses one message. */
    suspend fun askThread(mailbox: String, threadId: String, question: String, history: List<AskTurn> = emptyList(), messageId: String? = null): AskAnswer? = null

    /** `GET /v1/mail/mailboxes/{m}/messages/{id}/signals` (only when `features().signals`): facts about the message, never a verdict. */
    suspend fun signals(mailbox: String, messageId: String): List<MessageSignal> = emptyList()
}
