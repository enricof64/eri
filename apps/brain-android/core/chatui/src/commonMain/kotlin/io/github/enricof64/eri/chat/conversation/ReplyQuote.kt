// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.ReplyRef

/**
 * SPEC §350.3: quoted reply, the pure rules (no UI, no platform): who can be replied to, what the composer's quote
 * holds, where the quoted message is in the list. Common Kotlin on purpose (no `java.*`): iOS compiles it too.
 */
object ReplyQuote {
    /** The server keeps ≤ 200 chars of the quoted text (SPEC §350.2). */
    const val EXCERPT_MAX = 200

    /** What the composer's chip shows and what the turn's `reply_to` is built from. */
    fun chipOf(m: UiMessage): ReplyRef = ReplyRef(
        id = m.id,
        role = if (m.role == Role.USER) "user" else "assistant",
        name = if (m.role == Role.USER) m.senderName else "",
        excerpt = excerptOf(m.text),
    )

    /** Whitespace collapsed to single spaces, cut at [EXCERPT_MAX] with an ellipsis. */
    fun excerptOf(text: String): String {
        val flat = text.trim().replace(Regex("\\s+"), " ")
        return if (flat.length <= EXCERPT_MAX) flat else flat.take(EXCERPT_MAX - 1).trimEnd() + "…"
    }

    /**
     * «Rispondi» is offered on [m]: a stored user/assistant message, in a conversation that takes turns on the server
     * (not read-only, not the offline copy, not answered by the phone's model: those turns carry no `reply_to`),
     * while no edit is in progress and the message has text to quote.
     */
    fun canReply(state: ConversationState, m: UiMessage, editing: Boolean = false): Boolean =
        state.canSend && !state.local && !state.offlineCopy && state.conversation != null && !editing &&
            !m.local && !m.streaming && !m.isError && !m.backgroundResult && m.outcomes.isEmpty() &&
            m.kind == "message" && m.text.isNotBlank() && m.id != ""

    /** The id sent as `reply_to` for the turn; null when there is no quote or it belongs to another conversation. */
    fun target(chip: ReplyRef?, chipConversationId: String?, conversationId: String?): String? =
        chip?.id?.takeIf { chipConversationId != null && chipConversationId == conversationId }

    /** WhatsApp mirror: the reply is context for ERI only, never sent on WhatsApp (SPEC §350.5). */
    fun isWhatsApp(c: HistoryConversation?): Boolean =
        c != null && (c.channel.equals("whatsapp", ignoreCase = true) || c.effectiveCategory == ChatCategory.WHATSAPP)

    /** A quote WhatsApp sent (`external`) or without an id is display only. */
    fun tappable(q: ReplyRef): Boolean = !q.external && !q.id.isNullOrBlank()

    /** Where the quoted message is among [messages]: found, still on an older page, or not on this branch. */
    sealed interface Where {
        data class Found(val index: Int) : Where
        data object LoadMore : Where
        data object Missing : Where
    }

    fun locate(state: ConversationState, id: String): Where {
        val i = state.messages.indexOfFirst { it.id == id }
        return when {
            i >= 0 -> Where.Found(i)
            state.hasMore && !state.offlineCopy -> Where.LoadMore
            else -> Where.Missing
        }
    }

    /** The one who wrote the quote: the stored name, else «You» / the assistant's name. */
    fun who(q: ReplyRef, you: String, assistant: String): String =
        q.name.ifBlank { if (q.role == "user") you else assistant }
}
