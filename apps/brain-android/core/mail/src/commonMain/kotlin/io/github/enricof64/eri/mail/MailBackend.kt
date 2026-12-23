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
)

/** One operation of a batch: the server takes at most 20 operations and 200 message ids per call. */
data class OutOp(val op: MailOp, val ids: List<String>)

/** The phone's view of the server (docs/dev/eri-mail-core-contract.md). Reads only ever see the server's stored copy, never a provider. */
interface MailBackend {
    suspend fun mailboxes(): List<MailboxInfo>
    suspend fun inbox(filter: InboxFilter, cursor: String?, limit: Int = 50): InboxPage
    suspend fun search(q: String, accounts: List<String>, cursor: String?, limit: Int = 25): SearchPage
    suspend fun conversation(mailbox: String, cid: String): Conversation
    /** One message with its cleaned text. */
    suspend fun message(mailbox: String, id: String): ThreadMessage
    /** What changed in a mailbox's store since [cursor] (a version counter, not a delta). */
    suspend fun changes(mailbox: String, cursor: Long): ChangesAnswer
    /** Applies [ops] to [mailbox]; [idempotencyKey] makes a retry after a lost answer harmless. */
    suspend fun actions(mailbox: String, ops: List<OutOp>, idempotencyKey: String): ActionsResult
}
