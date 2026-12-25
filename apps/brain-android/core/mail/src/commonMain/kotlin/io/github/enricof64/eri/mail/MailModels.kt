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
    val subject: String = "",
    val snippet: String = "",
    val date: String = "",
    val flags: List<String> = emptyList(),
    @SerialName("has_att") val hasAtt: Boolean = false,
    val attachments: List<AttachmentInfo> = emptyList(),
    val containers: List<String> = emptyList(),
    val text: String? = null,
) {
    val seen: Boolean get() = "seen" in flags
}

@Serializable
data class Conversation(val cid: String = "", val mailbox: AccountChip = AccountChip(), val messages: List<ThreadMessage> = emptyList())

/** What the server says about writing to a mailbox (`write.available`: released by the operator and supported; `write_enabled`: the person's own switch). */
@Serializable
data class WriteInfo(val available: Boolean = false, val enabled: Boolean = false)

@Serializable
data class MailboxInfo(
    val id: String, val label: String = "", val address: String = "", val provider: String = "", val mode: String = "",
    val write: WriteInfo = WriteInfo(),
    @SerialName("write_enabled") val writeEnabled: Boolean = false,
) {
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
    ARCHIVE("archive"), UNARCHIVE("unarchive"), READ("read"), UNREAD("unread"), STAR("star"), UNSTAR("unstar");

    val inverse: MailOp get() = when (this) {
        ARCHIVE -> UNARCHIVE; UNARCHIVE -> ARCHIVE; READ -> UNREAD; UNREAD -> READ; STAR -> UNSTAR; UNSTAR -> STAR
    }

    companion object { fun of(wire: String): MailOp? = entries.firstOrNull { it.wire == wire } }
}
