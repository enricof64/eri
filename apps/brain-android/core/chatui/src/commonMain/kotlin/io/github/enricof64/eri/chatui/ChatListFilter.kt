// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.net.ConversationQuery

/**
 * The «All / Chat / Voice / Code» segments over the chat list, as on Android's drawer and the web sidebar.
 * [ALL] reads every category; [VOICE] is the assistant category AND every spoken chat (SPEC §78.4).
 */
enum class ChatListFilter(val category: ChatCategory?) {
    ALL(null), CHAT(ChatCategory.CHAT), VOICE(ChatCategory.ASSISTANT), CODE(ChatCategory.CODE);

    /** The server query of this filter; [q] is the search text (null = none). Pure, so it is unit-tested. */
    fun query(q: String?, limit: Int = 50): ConversationQuery = ConversationQuery(
        categories = setOfNotNull(category),
        q = q?.trim()?.takeIf { it.isNotEmpty() },
        limit = limit,
        voice = this == VOICE,
    )
}
