// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Wire models of the unified mail API (docs/dev/eri-mail-core-contract.md, section 2). Every field has a default so a server that adds
// or omits one never breaks the phone; unknown keys are ignored by BrainJson. Nothing here is logged: it is all mail text.

@Serializable
data class MailAddress(val name: String = "", val addr: String = "") {
    /** What a row shows: the display name, else the address. */
    val display: String get() = MailText.clean(name.ifBlank { addr })
}

/** The account chip of a conversation: which of the person's mailboxes it lives in. */
@Serializable
data class AccountChip(val id: String = "", val label: String = "", val address: String = "", val provider: String = "")

@Serializable
data class MatchInfo(
    val id: String = "", val subject: String = "", val snippet: String = "", val from: MailAddress = MailAddress(), val date: String = "",
)

/** One row of the unified inbox or of a search: a conversation of one mailbox, described by its newest message. */
@Serializable
data class ConversationItem(
    val cid: String,
    val mailbox: AccountChip = AccountChip(),
    val subject: String = "",
    val snippet: String = "",
    val from: MailAddress = MailAddress(),
    @SerialName("last_id") val lastId: String = "",
    @SerialName("thread_id") val threadId: String = "",
    val participants: List<String> = emptyList(),
    /** ISO 8601 UTC of the newest message. */
    val date: String = "",
    @SerialName("first_date") val firstDate: String = "",
    val count: Int = 1,
    val unread: Int = 0,
    val starred: Boolean = false,
    @SerialName("has_att") val hasAtt: Boolean = false,
    val labels: List<String> = emptyList(),
    val category: String = "unknown",
    @SerialName("needs_reply") val needsReply: Boolean = false,
    /** The SERVER's snooze (set from the web); the phone's own snooze is [DeviceSnooze]. */
    @SerialName("snoozed_until") val snoozedUntil: String? = null,
    /** Search only: the newest message that matched. */
    val match: MatchInfo? = null,
) {
    val key: String get() = "${mailbox.id}|$cid"
    val inInbox: Boolean get() = INBOX in labels
    val isUnread: Boolean get() = unread > 0

    companion object { const val INBOX = "INBOX" }
}

@Serializable
data class AccountState(
    val id: String = "", val label: String = "", val address: String = "", val provider: String = "",
    val included: Boolean = true, val reason: String? = null,
)

@Serializable
data class InboxPage(
    val items: List<ConversationItem> = emptyList(),
    @SerialName("next_cursor") val nextCursor: String? = null,
    val accounts: List<AccountState> = emptyList(),
)

@Serializable
data class SkippedMailbox(val id: String = "", val reason: String = "")

@Serializable
data class SearchPage(
    val items: List<ConversationItem> = emptyList(),
    @SerialName("next_cursor") val nextCursor: String? = null,
    val mode: String = "text",
    val skipped: List<SkippedMailbox> = emptyList(),
)

@Serializable
data class AttachmentInfo(val id: String = "", val name: String = "", val size: Long = 0, val mime: String = "")

/** One message of a conversation. [text] is null until its body was fetched (the conversation route lists, the message route carries the text). */
@Serializable
data class ThreadMessage(
    val id: String,
    @SerialName("thread_id") val threadId: String = "",
    val from: MailAddress = MailAddress(),
    val to: List<String> = emptyList(),
    val cc: List<String> = emptyList(),
    /** Only on a message the person SENT, and only when the provider kept it in the message's headers: never inferred, empty otherwise. */
    val bcc: List<String> = emptyList(),
    val subject: String = "",
    val snippet: String = "",
    val date: String = "",
    val flags: List<String> = emptyList(),
    @SerialName("has_att") val hasAtt: Boolean = false,
    val attachments: List<AttachmentInfo> = emptyList(),
    val containers: List<String> = emptyList(),
    val text: String? = null,
    @SerialName("has_html") val hasHtml: Boolean = false,
    /** The message's own headers offer a way out of the list (set by the server only when `features().unsubscribe`). */
    val unsubscribe: Boolean = false,
) {
    val seen: Boolean get() = "seen" in flags
}

@Serializable
data class Conversation(val cid: String = "", val mailbox: AccountChip = AccountChip(), val messages: List<ThreadMessage> = emptyList())

/** What the server says about writing to a mailbox (`write.available`: released by the operator and supported; `write_enabled`: the person's own switch). */
@Serializable
data class WriteInfo(val available: Boolean = false, val enabled: Boolean = false, val operator: Boolean = true, val supported: Boolean = true) {
    /** The person's own switch would change something: the server operator released writing and the mailbox supports it. */
    val canBeTurnedOn: Boolean get() = operator && supported && !enabled
}

/** What the server says about SENDING from a mailbox (`send.available`: the provider and the operator allow it; `enabled`: the person's own switch). */
@Serializable
data class SendInfo(
    val available: Boolean = false, val enabled: Boolean = false, val signature: String = "", val aliases: List<String> = emptyList(),
    @SerialName("undo_s") val undoS: Int = 10, val operator: Boolean = true,
) {
    /** The person's own switch would change something (the operator released sending). */
    val canBeTurnedOn: Boolean get() = operator && !enabled
}

/** How the server presents an AI agent's own mailbox: its name, its real address (`primary`) and its aliases (distinct addresses, listed beside it). */
@Serializable
data class MailboxIdentity(val name: String = "", val primary: String = "", val aliases: List<String> = emptyList())

@Serializable
data class MailboxInfo(
    val id: String, val label: String = "", val address: String = "", val provider: String = "", val mode: String = "",
    val write: WriteInfo = WriteInfo(),
    @SerialName("write_enabled") val writeEnabled: Boolean = false,
    /** `person` (the owner's own account) or `agent` (the mailbox of an AI agent: shown apart, read only). The server's `owner_kind`; absent = person. */
    @SerialName("owner_kind") val ownerKind: String = "person",
    val send: SendInfo = SendInfo(),
    val identity: MailboxIdentity? = null,
) {
    /** Every address of this mailbox, the real one first and then its aliases, without repeats. An alias never replaces the real address. */
    val addresses: List<String> get() = (listOf(identity?.primary.orEmpty().ifBlank { address }) + identity?.aliases.orEmpty()).filter { it.isNotBlank() }.distinctBy { it.lowercase() }
    val isAgent: Boolean get() = ownerKind == "agent"
    /**
     * The spam filter learns from "this is spam" / "never notify" and the like. The server runs it only for the person's own connected
     * mailboxes, so an assistant-owned one (answered `mail.unsupported`) must not offer these actions.
     */
    val canTeachFilter: Boolean get() = !isAgent
    /** Reply, forward and compose can start from this mailbox: never an agent's, and only where the server may send. */
    val canSend: Boolean get() = !isAgent && send.available
    /** Archive, star and read can reach this mailbox. When false the outbox would only collect refusals, so the screens do not offer them. */
    val canWrite: Boolean get() = write.available && (writeEnabled || write.enabled)
}

@Serializable
internal data class MailboxesAnswer(val mailboxes: List<MailboxInfo> = emptyList())

@Serializable
data class ChangesAnswer(val cursor: Long = 0, val changed: Boolean = true, val reset: Boolean = false)

@Serializable
data class FailedId(val id: String = "", val code: String = "")

@Serializable
data class ActionsResult(
    @SerialName("undo_id") val undoId: String? = null,
    val applied: List<String> = emptyList(),
    val failed: List<FailedId> = emptyList(),
)

/** The operations the phone sends, a subset of the server's `WRITE_OPS` (docs: SPEC 941.7). Flag = star. */
enum class MailOp(val wire: String) {
    ARCHIVE("archive"), UNARCHIVE("unarchive"), READ("read"), UNREAD("unread"), STAR("star"), UNSTAR("unstar"),
    TRASH("trash"), RESTORE("restore"), SPAM("spam"), NOT_SPAM("not_spam");

    val inverse: MailOp get() = when (this) {
        ARCHIVE -> UNARCHIVE; UNARCHIVE -> ARCHIVE; READ -> UNREAD; UNREAD -> READ; STAR -> UNSTAR; UNSTAR -> STAR
        TRASH -> RESTORE; RESTORE -> TRASH; SPAM -> NOT_SPAM; NOT_SPAM -> SPAM
    }

    companion object { fun of(wire: String): MailOp? = entries.firstOrNull { it.wire == wire } }
}

// ── folders, compose cards, contacts, AI assist ─────────────────────────────────

/** One folder of a mailbox (`GET /mailboxes/{m}/folders`). [role] is `inbox`, `sent`, `drafts`, `archive`, `trash`, `spam` or `none`. */
@Serializable
data class FolderInfo(val id: String = "", val name: String = "", val role: String = "none", val unread: Int = 0, val total: Int = 0,
    /** `folder` (a message is in one) or `label` (in many, as at Gmail): only labels can be added to and taken off a conversation. */
    val kind: String = "folder")

@Serializable
data class FoldersAnswer(val containers: List<FolderInfo> = emptyList())

/** Which optional pieces the server switched on (`GET /v1/mail/features`). Every key defaults to off: an older server never shows a button that would 404. */
@Serializable
data class MailFeatures(
    val contacts: Boolean = false,
    /** The safety signals of a message (`/messages/{id}/signals`). */
    val signals: Boolean = false,
    /** Smart replies are on (`/v1/mail/ai/features`, not `/features`: [MailRepository.features] fills it in). */
    @SerialName("ai_replies") val aiReplies: Boolean = false,
    /** Questions about a conversation (`/threads/{tid}/ai/ask`) are on; filled in from `/v1/mail/ai/features` like [aiReplies]. */
    @SerialName("ai_ask") val aiAsk: Boolean = false,
    /** Proposals found in a conversation (`/threads/{tid}/ai/extract`) are on; filled in from `/v1/mail/ai/features`. */
    @SerialName("ai_extract") val aiExtract: Boolean = false,
    /** Translating one message (`/messages/{id}/ai/translate`) is on; filled in from `/v1/mail/ai/features`. */
    @SerialName("ai_translate") val aiTranslate: Boolean = false,
    /** «Send to the Finance agent» (`/messages/{id}/ai/finance-order`) is on; filled in from `/v1/mail/ai/features`. */
    @SerialName("ai_finance_order") val aiFinanceOrder: Boolean = false,
    /** Calendar invitations are read (`/messages/{id}/invite`). */
    val invites: Boolean = false,
    /** They can be answered (`/messages/{id}/invite/answer`): the server also needs [invites]. */
    @SerialName("invite_answers") val inviteAnswers: Boolean = false,
    /** The unsubscribe assistant (`/messages/{id}/unsubscribe`). */
    val unsubscribe: Boolean = false,
    /** `POST /v1/mail/assist/draft` is there and a local model answers (the server's `mail_assist`). */
    @SerialName("mail_assist") val assistDraft: Boolean = false,
    /** The server's mail filter (labels, notification policy, feedback). Off = no chip, no feedback action, no policy screen. */
    @SerialName("mail_filter") val mailFilter: Boolean = false,
    /** Reply templates (`/templates`). */
    val templates: Boolean = false,
    /** Saved searches (`/saved-searches`). */
    @SerialName("saved_searches") val savedSearches: Boolean = false,
)

@Serializable
data class ContactSuggestion(val name: String = "", val addresses: List<String> = emptyList()) {
    val display: String get() = name.ifBlank { addresses.firstOrNull().orEmpty() }
}

@Serializable
internal data class ContactsAnswer(val contacts: List<ContactSuggestion> = emptyList())

@Serializable
data class FromOption(val name: String = "", val email: String = "", val default: Boolean = false)

/** The composer card of the server: it holds the text, the identity and the state of one message being written or sent. */
@Serializable
data class CardView(
    val id: String = "",
    /** `draft`, `sending` (inside the undo window), `sent`, `undone`, `failed`, `scheduled`, ... */
    val state: String = "draft",
    val account: String = "",
    val to: List<String> = emptyList(),
    val cc: List<String> = emptyList(),
    val subject: String = "",
    val body: String = "",
    val from: String = "",
    @SerialName("from_options") val fromOptions: List<FromOption> = emptyList(),
    @SerialName("send_as") val sendAs: List<String> = emptyList(),
    @SerialName("window_s") val windowS: Double = 10.0,
    @SerialName("undo_left_s") val undoLeftS: Double? = null,
    @SerialName("draft_rev") val draftRev: Int = 0,
    val result: String = "",
    /** The hidden recipients: only the author's own card shows them back, they are never in what the others receive. */
    val bcc: List<String> = emptyList(),
    /** The files on the card (absent when there are none). */
    val attachments: CardAttachments? = null,
)

/** The files of a card as the server counts them: what is attached, the total and the caps (`MAIL_ATTACH_MAX_*`). */
@Serializable
data class CardAttachments(
    val files: List<CardFile> = emptyList(),
    val count: Int = 0,
    val total: Long = 0,
    val limits: CardLimits = CardLimits(),
    /** `files` or `size` when the ticked files are over a cap; empty when they fit. */
    val over: String = "",
)

@Serializable
data class CardFile(
    val i: Int = 0, val name: String = "", val size: Long = 0, val source: String = "", val kind: String = "other",
    val include: Boolean = true, val problem: String = "",
)

@Serializable
data class CardLimits(val files: Int = 10, @SerialName("total_bytes") val totalBytes: Long = 20L * 1024 * 1024)

/** A file of the message being forwarded, named before anything is fetched. */
@Serializable
data class OriginalFile(val name: String = "", val size: Long = 0)

/** A file the server left out when it carried the original's files onto a forward: [why] is `limit`, `blocked`, `unreadable` or `unavailable`. */
@Serializable
data class SkippedFile(val name: String = "", val why: String = "")

@Serializable
data class CarryAnswer(val card: CardView = CardView(), @SerialName("attachments_skipped") val skipped: List<SkippedFile> = emptyList())

@Serializable
data class ComposeAnswer(
    @SerialName("card_id") val cardId: String = "", val nonce: String = "", val card: CardView = CardView(),
    /** A forward only: the files the original message has (the person chooses to add them, [MailBackend.cardCarryAttachments]). */
    @SerialName("original_attachments") val originalAttachments: List<OriginalFile> = emptyList(),
)

@Serializable
internal data class CardAnswer(val card: CardView = CardView())

/** What a compose starts from: a new message, or an answer to / forward of [messageId]. The server writes `Re:` / `Fwd:`, the quote and the reply headers. */
enum class ComposeMode(val wire: String) { NEW("new"), REPLY("reply"), REPLY_ALL("reply_all"), FORWARD("forward") }

/** The fields the person edits; the server cleans them again. [from] empty = keep the identity the card has. */
data class CardFields(val to: List<String>, val cc: List<String>, val subject: String, val body: String, val from: String = "", val rev: Int? = null, val bcc: List<String> = emptyList())

enum class SendMode(val wire: String) { NOW("now"), DRAFT("draft") }

/** The tones the assist offers (`tone` of the contract). */
enum class AssistTone(val wire: String) { FORMAL("formal"), NEUTRAL("neutral"), FRIENDLY("friendly"), SHORT("short") }

/** `mode` of `POST /v1/mail/assist/draft`. */
enum class AssistMode(val wire: String) { REPLY("reply"), REPLY_ALL("reply_all"), NEW("new"), REWRITE("rewrite"), SUMMARIZE("summarize") }

data class AssistRequest(
    val accountId: String, val mode: AssistMode, val messageId: String? = null,
    val instruction: String = "", val tone: AssistTone? = null, val currentText: String = "",
)

@Serializable
data class AssistResult(val text: String = "", val subject: String? = null, val language: String = "")

// ── the per-mailbox routes (an agent's mailbox, or a folder the unified inbox does not serve) ──

@Serializable
internal data class BoxRow(
    val id: String = "", @SerialName("thread_id") val threadId: String = "", val from: MailAddress = MailAddress(), val subject: String = "",
    val snippet: String = "", val date: String = "", val flags: List<String> = emptyList(), @SerialName("has_att") val hasAtt: Boolean = false,
    val containers: List<String> = emptyList(),
) {
    fun toItem(mailbox: String): ConversationItem = ConversationItem(
        cid = threadId.ifBlank { id }, mailbox = AccountChip(id = mailbox), subject = subject, snippet = snippet, from = from, lastId = id,
        threadId = threadId.ifBlank { id }, participants = listOf(from.display), date = date, firstDate = date, count = 1,
        unread = if ("seen" in flags) 0 else 1, starred = "flagged" in flags, hasAtt = hasAtt, labels = containers,
    )
}

@Serializable
internal data class BoxPage(val items: List<BoxRow> = emptyList(), @SerialName("next_cursor") val nextCursor: String? = null)

@Serializable
internal data class BoxThread(val messages: List<ThreadMessage> = emptyList())

@Serializable
internal data class DiscardAnswer(val id: String = "", val state: String = "")

// ── the server's mail filter (client side only: labels, feedback, per-account policy) ──

/** Labels the filter puts on a message; the app shows a chip for each it knows and ignores the rest. */
object FilterLabels {
    val KNOWN = listOf("needs_reply", "important", "newsletter", "updates", "promotions", "fyi", "phishing_suspected")
    /**
     * The chips a list row can show today: the server's inbox rows carry `needs_reply` and a `category` (newsletter, promo, notification), which map to
     * «to reply», «newsletter», «promotions» and «updates». Labels the filter puts in `labels` are shown as they are. `important`, `fyi` and
     * `phishing_suspected` appear once the server sends them on the rows or in the conversation.
     */
    fun of(item: ConversationItem): List<String> {
        val fromCategory = when (item.category) { "newsletter" -> "newsletter"; "promo" -> "promotions"; "notification" -> "updates"; else -> null }
        return KNOWN.filter { it in item.labels || it == "needs_reply" && item.needsReply || it == fromCategory }
    }
}

/** What the person can tell the filter about one message (`POST /v1/mail/filter/feedback`, field `action`). */
enum class FilterAction(val wire: String) { NOT_SPAM("not_spam"), SPAM("spam"), ALWAYS_NOTIFY("always_notify"), NEVER_NOTIFY("never_notify"), BLOCK_SENDER("block_sender") }

/**
 * The per-account policy (`GET/PUT /v1/mail/filter/policy`), the two fields the app edits: [mode] `tag_only` (labels only, the default) or `sort`
 * (the server moves junk into the folders the person chose in ERI Brain), [notify] `all`, `important_only` or `none`. The server keeps more
 * (folders, sender lists as hashes, the shadow period): the app neither reads nor sends them, and the PUT carries only what changed.
 */
@Serializable
data class FilterPolicy(
    @SerialName("account_id") val accountId: String = "",
    val mode: String = "tag_only",
    val notify: String = "all",
)
