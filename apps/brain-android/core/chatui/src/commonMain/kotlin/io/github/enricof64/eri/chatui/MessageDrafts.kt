package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.MessageRules
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ReplyRef
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/** SPEC §350: the quote in the composer, and the conversation it was taken from (a quote never follows the person to another chat). */
data class ReplyDraft(val conversationId: String, val quote: ReplyRef)

/**
 * The composer's two drafts: the question being edited, or the message being replied to (never both). A plain class
 * ([ChatController] owns one), so the rules are tested without a screen. Everything is in memory: leaving the chat drops it.
 */
class MessageDrafts {
    private val _editing = MutableStateFlow<UiMessage?>(null)
    val editing: StateFlow<UiMessage?> = _editing.asStateFlow()
    private val _reply = MutableStateFlow<ReplyDraft?>(null)
    val reply: StateFlow<ReplyDraft?> = _reply.asStateFlow()

    /** «Edit» on [m]: its text goes to the composer (the screen does that), the next turn cuts the branch before it. */
    fun startEdit(s: ConversationState, m: UiMessage): Boolean {
        if (!MessageRules.canEdit(s, m)) return false
        _reply.value = null
        _editing.value = m
        return true
    }

    fun cancelEdit() { _editing.value = null }

    /** «Reply» on [m]: the composer shows its quote; the next turn carries `reply_to`. Refused while an edit is open. */
    fun startReply(s: ConversationState, m: UiMessage): Boolean {
        if (!ReplyQuote.canReply(s, m, editing = _editing.value != null)) return false
        val cid = s.conversation?.id ?: return false
        _reply.value = ReplyDraft(cid, ReplyQuote.chipOf(m))
        return true
    }

    fun cancelReply() { _reply.value = null }

    fun clear() { _editing.value = null; _reply.value = null }

    /** The drafts as a turn in [conversationId] sends them, and both are cleared. A quote of another chat is dropped. */
    fun take(conversationId: String?): MessageRules.Outgoing {
        val edit = _editing.value
        val draft = _reply.value?.takeIf { edit == null }
        _editing.value = null
        _reply.value = null
        val replyTo = ReplyQuote.target(draft?.quote, draft?.conversationId, conversationId)
        return MessageRules.Outgoing(
            edit = edit,
            parentId = edit?.let { ConversationReducer.editParent(it) },
            quote = draft?.quote?.takeIf { replyTo != null },
            replyTo = replyTo,
        )
    }

    /** After the messages changed under a draft (a branch switch): a draft whose message is gone is dropped. */
    fun prune(messages: List<UiMessage>) {
        if (_editing.value?.let { MessageRules.survives(it.id, messages) } == false) _editing.value = null
        _reply.update { d -> d?.takeIf { MessageRules.survives(it.quote.id.orEmpty(), messages) } }
    }
}
