// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MessageRules
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ReplyRef
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update

/** SPEC §350: the quote in the composer, and the conversation it was taken from (a quote never follows the person to another chat). */
data class ReplyDraft(val conversationId: String, val quote: ReplyRef)

/**
 * The composer's two drafts: the question being edited, or the message being replied to (never both). They live in the
 * [ConversationViewModel], which sends them with the turn; this is the host's way to ask for them, with the rules of the iOS
 * screens (an edit only where [MessageRules.canEdit] says so).
 */
class MessageDrafts(private val conv: ConversationViewModel) {
    val editing: StateFlow<UiMessage?> get() = conv.editing
    val reply: StateFlow<ReplyDraft?> by lazy { DerivedStateFlow(listOf(conv.replyTo)) { conv.replyTo.value?.let { ReplyDraft(it.conversationId, it.quote) } } }

    /** «Edit» on [m]: its text goes to the composer (the screen does that), the next turn cuts the branch before it. */
    fun startEdit(s: ConversationState, m: UiMessage): Boolean {
        if (!MessageRules.canEdit(s, m)) return false
        conv._replyTo.value = null
        conv._editing.value = m
        return true
    }

    fun cancelEdit() { conv.cancelEdit() }

    /** «Reply» on [m]: the composer shows its quote; the next turn carries `reply_to`. Refused while an edit is open. */
    fun startReply(s: ConversationState, m: UiMessage): Boolean {
        if (!ReplyQuote.canReply(s, m, editing = conv.editing.value != null)) return false
        val cid = s.conversation?.id ?: return false
        conv._replyTo.value = ConversationViewModel.ReplyDraft(cid, ReplyQuote.chipOf(m))
        return true
    }

    fun cancelReply() { conv.cancelReply() }

    fun clear() { conv._editing.value = null; conv._replyTo.value = null }

    /** After the messages changed under a draft (a branch switch): a draft whose message is gone is dropped. */
    fun prune(messages: List<UiMessage>) {
        if (conv.editing.value?.let { MessageRules.survives(it.id, messages) } == false) conv._editing.value = null
        conv._replyTo.update { d -> d?.takeIf { MessageRules.survives(it.quote.id.orEmpty(), messages) } }
    }
}
