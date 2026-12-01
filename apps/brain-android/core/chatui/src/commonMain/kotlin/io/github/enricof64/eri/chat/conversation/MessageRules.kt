// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ReplyRef

/**
 * The pure rules of the actions under a message (edit, branch switch, reply draft): who may be edited, when the
 * «1/2» switcher works, what survives a branch switch. No UI, no platform; ERI Chat on iOS uses them through
 * [io.github.enricof64.eri.chatui.MessageDrafts]. Android's `ConversationViewModel` keeps its own copy of the
 * edit rule for now and is not touched.
 */
object MessageRules {
    /** SPEC §350.2: `reply_to` names a message the server does not find in this conversation. */
    const val ERROR_REPLY_NOT_FOUND = "history.reply_not_found"

    /**
     * «Edit» is offered on [m]: a stored question of the person, in a chat that takes turns on the server, while
     * nothing is running. Not on a card outcome, a background report, a failed bubble or a phone-model turn.
     */
    fun canEdit(state: ConversationState, m: UiMessage): Boolean =
        m.role == Role.USER && state.canSend && !state.local && !state.offlineCopy && state.conversation != null &&
            !state.loading && !ConversationReducer.running(state) &&
            !m.local && !m.streaming && !m.isError && !m.backgroundResult && m.outcomes.isEmpty() &&
            m.kind == "message" && m.id != ""

    /** The «‹ 2/3 ›» arrows work: a stored chat on the server, nothing running (a switch reloads the page). */
    fun canSwitchBranch(state: ConversationState): Boolean =
        state.conversation != null && !state.loading && !state.offlineCopy && !state.local && !ConversationReducer.running(state)

    /** The switcher is drawn on [m] (it has alternatives, is stored, and this chat can switch). */
    fun showsSwitcher(state: ConversationState, m: UiMessage): Boolean =
        m.siblings != null && !m.local && !m.streaming && canSwitchBranch(state)

    /** A draft (edit or reply) whose message is not in [messages] any more (a branch switch dropped it) is void. */
    fun survives(messageId: String, messages: List<UiMessage>): Boolean = messages.any { it.id == messageId }

    /** What a turn sends for the drafts: the edited message's parent (`root` for the first question) and the quote id. */
    data class Outgoing(val edit: UiMessage?, val parentId: String?, val quote: ReplyRef?, val replyTo: String?)
}
