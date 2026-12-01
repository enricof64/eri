// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * «Non va» on an ERI answer (SPEC §152): the person's report and its automatic
 * diagnosis. `GET|POST /v1/history/conversations/{cid}/messages/{mid}/feedback`.
 */
@Serializable
data class ChatFeedbackRequest(val note: String = "")

@Serializable
data class ChatFeedbackResponse(val feedback: ChatFeedback? = null)

@Serializable
data class ChatFeedback(
    val id: String,
    /** `queued` | `running` | `done` | `failed`. */
    val status: String = "queued",
    val note: String = "",
    val verdict: FeedbackVerdict? = null,
    val ticket: FeedbackTicket? = null,
    /** Why no ticket: `no_project` (none chosen in Settings) or the server's error code. */
    @SerialName("ticket_skipped") val ticketSkipped: String? = null,
    val error: String? = null,
) {
    val pending: Boolean get() = status == "queued" || status == "running"
    val failed: Boolean get() = status == "failed"
}

@Serializable
data class FeedbackVerdict(
    @SerialName("what_went_wrong") val whatWentWrong: String = "",
    val cause: String = "",
    val evidence: List<String> = emptyList(),
    /** retrieval | tool_error | timeout | reasoning | prompt | ux | data */
    val category: String = "reasoning",
    /** low | medium | high */
    val severity: String = "medium",
    val confidence: String = "low",
    val fix: String = "",
)

@Serializable
data class FeedbackTicket(
    val key: String? = null,
    val id: String? = null,
    @SerialName("space_id") val spaceId: String? = null,
    @SerialName("project_id") val projectId: String? = null,
)

object ChatFeedbacks {
    const val NOTE_MAX = 300

    /** May [person] report this conversation's answers? Its owner only: not a
     * shared account's chat nor a read-only one; in a work space only its author. */
    fun canReport(conv: HistoryConversation?, person: String?): Boolean {
        if (conv == null || conv.shared || conv.readOnly) return false
        if (conv.spaceId != null) return !person.isNullOrBlank() && conv.author == person
        return true
    }

    /** The note as sent: one line, spaces collapsed, at most [NOTE_MAX] characters. */
    fun note(raw: String): String = raw.split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ").take(NOTE_MAX)
}
